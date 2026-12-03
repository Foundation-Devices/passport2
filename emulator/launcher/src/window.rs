// SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

//! The window: blit shows the [`Face`], the frames of core-emu come from a
//! thread, and the actions of the user go to core-emu as command lines.

use std::cell::RefCell;
use std::path::PathBuf;
use std::rc::Rc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};

use blit_desktop::{Application, Config, EventLoopProxy, Session, TaskScope};
use blit_gui::image::{ImageData, ImageFormat, ImagePixels};

use crate::face::{self, Action, Face};
use crate::graphics::{DesktopContext, Graphics, Ui};
use crate::link::Link;

/// What the user chose that needs a new start of core-emu.
pub enum Restart {
    Firmware(PathBuf),
    Bootloader(PathBuf),
    NewPassport,
}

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
    link: Link,
    ended: Arc<AtomicBool>,
    restart: Rc<RefCell<Option<Restart>>>,
}

thread_local! {
    static START: RefCell<Option<Start>> = const { RefCell::new(None) };
}

struct App {
    face: Face,
    link: Link,
    latest: Arc<Mutex<Latest>>,
    seen: u64,
    ended: Arc<AtomicBool>,
    restart: Rc<RefCell<Option<Restart>>>,
    tasks: TaskScope<Self>,
    wake: EventLoopProxy<()>,
    choosing: bool,
    screenshots: u32,
}

impl App {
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
                Choice::Firmware | Choice::Bootloader => {
                    let restart = if matches!(choice, Choice::Bootloader) {
                        Restart::Bootloader(path)
                    } else {
                        Restart::Firmware(path)
                    };
                    app.restart.replace(Some(restart));
                    app.ended.store(true, Ordering::Relaxed);
                    None
                }
                Choice::Sd => Some((format!("sd {}", path.display()), name, true)),
                Choice::Camera => Some((format!("camera {}", path.display()), name, false)),
            };
            if let Some((line, name, sd)) = line {
                match app.link.run(&line) {
                    Ok(()) if sd => app.face.sd = name,
                    Ok(()) => app.face.camera = name,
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
                    self.face.sd.clear();
                }
            }
            Action::CameraOff => {
                if self.link.run("camera off").is_ok() {
                    self.face.camera.clear();
                }
            }
            Action::NewPassport => {
                self.restart.replace(Some(Restart::NewPassport));
                self.ended.store(true, Ordering::Relaxed);
            }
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
    /// A new frame of core-emu, or its end.
    type Input = ();
    type Graphics = Graphics;
    type Context = DesktopContext;

    fn new(proxy: EventLoopProxy<()>, tasks: TaskScope<Self>, context: &mut DesktopContext) -> Self {
        let Start { mut face, link, ended, restart } = START.take().unwrap();
        face.skins = upload_skins(context);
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
        // the speed comes once a second: a look at it as often, with a still screen too
        std::thread::spawn({
            let proxy = proxy.clone();
            move || {
                while proxy.send_event(()).is_ok() {
                    std::thread::sleep(std::time::Duration::from_secs(1));
                }
            }
        });
        App { face, link, latest, seen: 0, ended, restart, tasks, wake: proxy, choosing: false, screenshots: 0 }
    }

    fn input(&mut self, _: ()) {}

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

/// Shows the window until the user closes it or core-emu ends; the new start
/// the user chose, if any.
pub fn run(face: Face, link: Link) -> Result<Option<Restart>, String> {
    let (width, height) = face.size();
    let ended = Arc::new(AtomicBool::new(false));
    let restart = Rc::new(RefCell::new(None));
    START.set(Some(Start { face, link, ended: ended.clone(), restart: restart.clone() }));
    let mut session = Session::<App>::new(Config {
        title: "Passport Core".into(),
        width: width as u32,
        height: height as u32,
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
    // the end of the session ends the link, and the link ends core-emu
    drop(session);
    Ok(restart.take())
}
