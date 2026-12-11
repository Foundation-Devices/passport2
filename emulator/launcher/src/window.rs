// SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

//! The window: blit shows the [`Face`], the frames of core-emu come from a
//! thread, and the actions of the user go to core-emu as command lines. A new
//! firmware, bootloader or Passport is a new core-emu in the same window: winit
//! makes one event loop in a process.

use std::cell::RefCell;
use std::os::unix::net::UnixListener;
use std::path::PathBuf;
use std::process::Child;
use std::rc::Rc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, Receiver};
use std::sync::{Arc, Mutex};

use blit_desktop::{Application, Config, EventLoopProxy, Session, TaskScope};
use blit_gui::image::{ImageData, ImageFormat, ImagePixels};

use crate::emu::{Emu, Restart, file_name};
use crate::face::{self, Action, Face};
use crate::graphics::{DesktopContext, Graphics, Ui};
use crate::link::Link;
use crate::listen::{self, Request};

/// What a file dialog chooses.
#[derive(Clone, Copy)]
enum Choice {
    Firmware,
    Bootloader,
    Sd,
    Camera,
}

/// The last frame of core-emu, from the thread of the frames.
#[derive(Default)]
struct Latest {
    count: u64,
    size: (usize, usize),
    pixels: Vec<u8>,
    ended: bool,
}

/// Blit makes the application: it takes its parts from here.
struct Start {
    face: Face,
    emu: Emu,
    child: Rc<RefCell<Child>>,
    link: Link,
    listener: Option<UnixListener>,
    ended: Arc<AtomicBool>,
    failure: Rc<RefCell<Option<String>>>,
}

thread_local! {
    static START: RefCell<Option<Start>> = const { RefCell::new(None) };
}

struct App {
    face: Face,
    emu: Emu,
    /// The running core-emu: `run` waits for its end.
    child: Rc<RefCell<Child>>,
    link: Link,
    /// The lines of the clients of `--listen`.
    requests: Receiver<Request>,
    latest: Arc<Mutex<Latest>>,
    seen: u64,
    ended: Arc<AtomicBool>,
    /// Why the window ended, when core-emu could not start again.
    failure: Rc<RefCell<Option<String>>>,
    tasks: TaskScope<Self>,
    wake: EventLoopProxy<()>,
    choosing: bool,
    screenshots: u32,
}

/// The frames of core-emu from a thread, the last one for the window.
fn watch(link: &Link, proxy: &EventLoopProxy<()>) -> Arc<Mutex<Latest>> {
    let latest = Arc::new(Mutex::new(Latest::default()));
    let mut frames = link.frames();
    std::thread::spawn({
        let (latest, proxy) = (latest.clone(), proxy.clone());
        move || {
            let mut pixels = Vec::new();
            loop {
                let result = frames.update(&mut pixels);
                let mut l = latest.lock().unwrap();
                match result {
                    Ok(()) => {
                        l.count += 1;
                        l.size = frames.size();
                        l.pixels.clone_from(&pixels);
                    }
                    Err(_) => l.ended = true,
                }
                let ended = l.ended;
                drop(l);
                proxy.send_event(()).ok();
                if ended {
                    break;
                }
            }
        }
    });
    latest
}

impl App {
    /// A new core-emu in this window, with the choice of the user.
    fn restart(&mut self, restart: Restart) {
        let restarted = self.emu.restart(restart, &mut self.child.borrow_mut(), &mut self.link);
        match restarted {
            Ok(()) => {
                self.latest = watch(&self.link, &self.wake);
                self.seen = 0;
                self.face.held.clear();
                self.face.firmware = file_name(&self.emu.firmware);
                self.face.bootloader = file_name(&self.emu.bootloader);
            }
            Err(e) => {
                self.failure.replace(Some(e));
                self.ended.store(true, Ordering::Relaxed);
            }
        }
    }

    /// The last frame of core-emu as the picture of the screen.
    fn upload(&mut self, context: &mut DesktopContext) {
        let latest = self.latest.lock().unwrap();
        if latest.ended {
            self.ended.store(true, Ordering::Relaxed);
        }
        if latest.count == self.seen || latest.pixels.is_empty() {
            return;
        }
        self.seen = latest.count;
        let (width, height) = latest.size;
        let data = ImageData::new(
            ImagePixels::Owned(latest.pixels.clone().into()),
            ImageFormat::Rgba8,
            width as u32,
            height as u32,
        );
        drop(latest);
        self.face.screen = (width, height);
        match context.create_image(data) {
            Ok(picture) => self.face.picture = Some(picture),
            Err(e) => eprintln!("core-launcher: the picture of the screen: {e}"),
        }
        self.face.display_on = self.link.display_on().unwrap_or(false);
    }

    fn choose(&mut self, choice: Choice) {
        if self.choosing {
            return;
        }
        self.choosing = true;
        let dialog = rfd::AsyncFileDialog::new();
        let dialog = match choice {
            Choice::Firmware => dialog.set_title("Firmware of the Passport").add_filter("Passport firmware", &["bin"]),
            Choice::Bootloader => {
                dialog.set_title("Bootloader of the Passport").add_filter("Bootloader", &["elf", "bin"])
            }
            Choice::Sd => dialog.set_title("Image of a microSD card").add_filter("Disk image", &["img", "raw"]),
            Choice::Camera => dialog.set_title("Picture for the camera").add_filter("PNG picture", &["png"]),
        }
        .pick_file();
        self.tasks.spawn(async move |cx| {
            let file = dialog.await;
            let mut app = cx.borrow();
            app.choosing = false;
            let Some(file) = file else { return };
            let path = file.path().to_path_buf();
            let name = path.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
            let line = match choice {
                Choice::Firmware => {
                    app.restart(Restart::Firmware(path));
                    None
                }
                Choice::Bootloader => {
                    app.restart(Restart::Bootloader(path));
                    None
                }
                Choice::Sd => Some((format!("sd {}", path.display()), path, name, true)),
                Choice::Camera => Some((format!("camera {}", path.display()), path, name, false)),
            };
            // the card and the picture stay for the next start
            if let Some((line, path, name, sd)) = line {
                match app.link.run(&line) {
                    Ok(()) if sd => (app.emu.sd, app.face.sd) = (Some(path), name),
                    Ok(()) => (app.emu.camera, app.face.camera) = (Some(path), name),
                    Err(e) => println!("core-launcher: {e}"),
                }
            }
            app.wake.send_event(()).ok();
        });
    }

    fn act(&mut self, action: Action) {
        let line = match &action {
            Action::Key(name, down) => Some(format!("key {name} {}", if *down { "down" } else { "up" })),
            Action::Power(down) => Some(format!("power {}", if *down { "down" } else { "up" })),
            Action::Battery(level) => Some(format!("battery {level}")),
            _ => None,
        };
        if let Action::Battery(level) = action {
            self.emu.battery = level;
        }
        if let Some(line) = line {
            if self.link.send(&line).is_err() {
                self.ended.store(true, Ordering::Relaxed);
            }
            return;
        }
        match action {
            Action::Screenshot => self.screenshot(),
            Action::ChooseFirmware => self.choose(Choice::Firmware),
            Action::ChooseBootloader => self.choose(Choice::Bootloader),
            Action::ChooseSd => self.choose(Choice::Sd),
            Action::ChooseCamera => self.choose(Choice::Camera),
            Action::EjectSd => {
                if self.link.run("sd off").is_ok() {
                    self.emu.sd = None;
                    self.face.sd.clear();
                }
            }
            Action::CameraOff => {
                if self.link.run("camera off").is_ok() {
                    self.emu.camera = None;
                    self.face.camera.clear();
                }
            }
            Action::NewPassport => self.restart(Restart::NewPassport),
            // the face fits itself to the new scale
            Action::Scale(_) | Action::Key(..) | Action::Power(_) | Action::Battery(_) => {}
        }
    }

    /// Writes the screen of the Passport to the first free core-N.png.
    fn screenshot(&mut self) {
        let latest = self.latest.lock().unwrap();
        let (width, height) = latest.size;
        if latest.pixels.is_empty() {
            return;
        }
        let path = loop {
            self.screenshots += 1;
            let path = PathBuf::from(format!("core-{}.png", self.screenshots));
            if !path.exists() {
                break path;
            }
        };
        let rgb: Vec<u8> = latest.pixels.chunks(4).flat_map(|p| [p[0], p[1], p[2]]).collect();
        let written = std::fs::File::create(&path).map_err(|e| e.to_string()).and_then(|file| {
            let mut encoder = png::Encoder::new(std::io::BufWriter::new(file), width as u32, height as u32);
            encoder.set_color(png::ColorType::Rgb);
            encoder.write_header().and_then(|mut w| w.write_image_data(&rgb)).map_err(|e| e.to_string())
        });
        match written {
            Ok(()) => println!("core-launcher: wrote {}", path.display()),
            Err(e) => println!("core-launcher: {}: {e}", path.display()),
        }
    }
}

impl Application for App {
    /// A new frame of core-emu, its end, or a line of a client.
    type Input = ();
    type Graphics = Graphics;
    type Context = DesktopContext;

    fn new(proxy: EventLoopProxy<()>, tasks: TaskScope<Self>, context: &mut DesktopContext) -> Self {
        let Start { mut face, emu, child, link, listener, ended, failure } = START.take().unwrap();
        face.skins = upload_skins(context);
        let (sender, requests) = mpsc::channel();
        if let Some(listener) = listener {
            let wake = proxy.clone();
            listen::serve(listener, sender, move || {
                wake.send_event(()).ok();
            });
        }
        let latest = watch(&link, &proxy);
        // the speed comes once a second: a look at it as often, with a still screen too
        std::thread::spawn({
            let proxy = proxy.clone();
            move || {
                while proxy.send_event(()).is_ok() {
                    std::thread::sleep(std::time::Duration::from_secs(1));
                }
            }
        });
        App {
            face,
            emu,
            child,
            link,
            requests,
            latest,
            seen: 0,
            ended,
            failure,
            tasks,
            wake: proxy,
            choosing: false,
            screenshots: 0,
        }
    }

    fn input(&mut self, _: ()) {
        while let Ok((line, to)) = self.requests.try_recv() {
            // core-emu ended: the client gets an error
            self.link.forward(&line, to).ok();
        }
    }

    fn build(&mut self, mut ui: Ui<'_>) {
        self.face.speed = self.link.stats();
        self.upload(ui.context_mut());
        let mut actions = Vec::new();
        self.face.build(ui, &mut actions);
        for action in actions {
            self.act(action);
        }
    }
}

/// The pictures of the color and of the mono Passport, for the face.
pub fn upload_skins(
    context: &mut DesktopContext,
) -> Option<[(blit_gui::image::ImageHandle, blit_gui::color::Color); 2]> {
    let mut upload = |skin: &face::Skin| -> Result<_, String> {
        let (data, around) = skin.decode()?;
        Ok((context.create_image(data).map_err(|e| e.to_string())?, around))
    };
    match (upload(&face::COLOR), upload(&face::MONO)) {
        (Ok(color), Ok(mono)) => Some([color, mono]),
        (Err(e), _) | (_, Err(e)) => {
            eprintln!("core-launcher: the picture of the Passport: {e}");
            None
        }
    }
}

/// Shows the window until the user closes it or core-emu ends. On every way out the link is
/// closed, so the core-emu of `child` ends too: the caller waits for it.
pub fn run(
    face: Face,
    emu: Emu,
    child: Rc<RefCell<Child>>,
    link: Link,
    listener: Option<UnixListener>,
) -> Result<(), String> {
    let (width, height) = face.size();
    let ended = Arc::new(AtomicBool::new(false));
    let failure = Rc::new(RefCell::new(None));
    START.set(Some(Start { face, emu, child, link, listener, ended: ended.clone(), failure: failure.clone() }));
    let shown = show(width as u32, height as u32, &ended);
    // the link of a window that did not open
    drop(START.take());
    shown?;
    failure.take().map_or(Ok(()), Err)
}

/// The end of the session ends the link, and the link ends core-emu.
fn show(width: u32, height: u32, ended: &AtomicBool) -> Result<(), String> {
    let mut session = Session::<App>::new(Config {
        title: "Passport Core".into(),
        width,
        height,
        context: DesktopContext::new(Graphics::window()),
    })
    .map_err(|e| format!("no window: {e}"))?;
    // Blit has no call that ends its event loop: each event is a look at the end.
    while !ended.load(Ordering::Relaxed) {
        match session.pump(None) {
            Ok(true) => {}
            Ok(false) => break,
            Err(e) => return Err(format!("the window stopped: {e}")),
        }
    }
    Ok(())
}
