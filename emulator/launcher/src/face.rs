// SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

//! What the window shows: the Passport (its screen above its keypad) and, at
//! its right, the panel of the controls of the emulator. Drawing only: what
//! the user does comes back as [`Action`]s.
//!
//! The Passport is the picture of the device of the simulator
//! (`simulator/background-gen1.2.png` for the color Passport,
//! `background-gen1.png` for the Founders Edition), with the screen of the
//! emulator in its window and its keys where they are on the picture. It
//! takes the room the window leaves it, up to the chosen scale.

use blit::input::Key;
use blit::input::{KeyInput, Modifiers};
use blit::{KeyboardEvent, Sides, state};
use blit_gui::color::Color;
use blit_gui::image::{Image, ImageData, ImageFit, ImageFormat, ImageHandle, ImagePixels, ImageSampling};
use blit_gui::rectangle::Rectangle;
use blit_gui::style::BorderRadius;
use blit_gui::text::{Text, TextStyle};
use blit_gui_widget::interact;
use blit_gui_widget::layout::{Align, Justify, Sizing, absolute, flex};

use crate::graphics::Ui;

pub const WINDOW: Color = Color::rgb(0x1c, 0x1c, 0x1e);
const PANEL: Color = Color::rgb(0x2c, 0x2c, 0x2e);
const HOVER: Color = Color::rgb(0x3a, 0x3a, 0x3c);
const PRESSED: Color = Color::rgb(0x48, 0x48, 0x4a);
const CHOSEN: Color = Color::rgb(0x63, 0x63, 0x66);
const TEXT: Color = Color::rgb(0xe5, 0xe5, 0xea);
const DIM_TEXT: Color = Color::rgb(0x98, 0x98, 0x9d);
/// A key held down, over the picture.
const KEY_DOWN: Color = Color::rgba(0xff, 0xff, 0xff, 0x50);
const BEZEL: Color = Color::rgb(0x08, 0x08, 0x0a);

pub const PANEL_WIDTH: f32 = 200.0;
pub const SCALES: [f32; 3] = [1.0, 1.5, 2.0];
pub const SCALE_NAMES: [&str; 3] = ["1×", "1.5×", "2×"];

/// A picture of the device: its PNG file, its size, the place of the
/// screen (left, top, width, height) and of each key, in its pixels
/// (simulator/simulator.py).
pub struct Skin {
    png: &'static [u8],
    size: (f32, f32),
    screen: [f32; 4],
    keys: &'static [(&'static str, [f32; 4])],
}

/// A key of the keypad of the picture: the 4 x 3 keys from `left`, `top`.
const fn keypad(left: f32, top: f32, width: f32, height: f32) -> [(&'static str, [f32; 4]); 12] {
    let names = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "*", "0", "#"];
    let mut keys = [("", [0.0; 4]); 12];
    let mut i = 0;
    while i < 12 {
        let (row, column) = ((i / 3) as f32, (i % 3) as f32);
        keys[i] = (names[i], [left + column * width, top + row * height, width, height]);
        i += 1;
    }
    keys
}

const COLOR_KEYPAD: [(&str, [f32; 4]); 12] = keypad(84.0, 605.0, 82.0, 70.0);
const COLOR_KEYS: [(&str, [f32; 4]); 18] = [
    ("up", [188.0, 484.0, 36.0, 46.0]),
    ("down", [188.0, 550.0, 36.0, 46.0]),
    ("left", [147.0, 516.0, 36.0, 46.0]),
    ("right", [231.0, 516.0, 36.0, 46.0]),
    ("ok", [280.0, 468.0, 48.0, 120.0]),
    ("back", [85.0, 468.0, 48.0, 120.0]),
    COLOR_KEYPAD[0],
    COLOR_KEYPAD[1],
    COLOR_KEYPAD[2],
    COLOR_KEYPAD[3],
    COLOR_KEYPAD[4],
    COLOR_KEYPAD[5],
    COLOR_KEYPAD[6],
    COLOR_KEYPAD[7],
    COLOR_KEYPAD[8],
    COLOR_KEYPAD[9],
    COLOR_KEYPAD[10],
    COLOR_KEYPAD[11],
];
const MONO_KEYPAD: [(&str, [f32; 4]); 12] = keypad(87.0, 610.0, 83.0, 60.0);
const MONO_KEYS: [(&str, [f32; 4]); 18] = [
    ("up", [182.0, 434.0, 49.0, 50.0]),
    ("down", [182.0, 534.0, 49.0, 50.0]),
    ("left", [133.0, 484.0, 49.0, 50.0]),
    ("right", [231.0, 484.0, 49.0, 50.0]),
    ("ok", [281.0, 472.0, 50.0, 75.0]),
    ("back", [77.0, 472.0, 50.0, 75.0]),
    MONO_KEYPAD[0],
    MONO_KEYPAD[1],
    MONO_KEYPAD[2],
    MONO_KEYPAD[3],
    MONO_KEYPAD[4],
    MONO_KEYPAD[5],
    MONO_KEYPAD[6],
    MONO_KEYPAD[7],
    MONO_KEYPAD[8],
    MONO_KEYPAD[9],
    MONO_KEYPAD[10],
    MONO_KEYPAD[11],
];

pub static COLOR: Skin = Skin {
    png: include_bytes!("../../../simulator/background-gen1.2.png"),
    size: (410.0, 933.0),
    screen: [88.0, 104.0, 240.0, 320.0],
    keys: &COLOR_KEYS,
};
pub static MONO: Skin = Skin {
    png: include_bytes!("../../../simulator/background-gen1.png"),
    size: (410.0, 933.0),
    screen: [90.0, 104.0, 230.0, 303.0],
    keys: &MONO_KEYS,
};

impl Skin {
    /// The picture for a screen of this size.
    pub fn for_screen(screen: (usize, usize)) -> &'static Skin {
        if screen == (230, 303) { &MONO } else { &COLOR }
    }

    /// The pixels of the picture (RGBA), and the colour around the device.
    pub fn decode(&self) -> Result<(ImageData, Color), String> {
        let mut decoder = png::Decoder::new(std::io::Cursor::new(self.png));
        decoder.set_transformations(png::Transformations::normalize_to_color8() | png::Transformations::ALPHA);
        let mut reader = decoder.read_info().map_err(|e| e.to_string())?;
        let mut pixels = vec![0; reader.output_buffer_size().ok_or("too large")?];
        let info = reader.next_frame(&mut pixels).map_err(|e| e.to_string())?;
        pixels.truncate(info.buffer_size());
        // the background of the picture, at the left of its middle
        let at = (info.width as usize * (info.height as usize / 2) + 2) * 4;
        let around = Color::rgb(pixels[at], pixels[at + 1], pixels[at + 2]);
        let data = ImageData::new(ImagePixels::Owned(pixels.into()), ImageFormat::Rgba8, info.width, info.height);
        Ok((data, around))
    }

    /// The key at a place of the picture.
    fn key_at(&self, x: f32, y: f32) -> Option<&'static str> {
        self.keys.iter().find(|(_, [l, t, w, h])| x >= *l && x < l + w && y >= *t && y < t + h).map(|k| k.0)
    }

    fn key_place(&self, name: &str) -> Option<[f32; 4]> {
        self.keys.iter().find(|k| k.0 == name).map(|k| k.1)
    }
}

/// The key of the Passport for a key of the keyboard of the computer.
pub fn key_for(key: &Key) -> Option<&'static str> {
    const DIGITS: [&str; 10] = ["0", "1", "2", "3", "4", "5", "6", "7", "8", "9"];
    Some(match key {
        Key::Character(c) => match c {
            '0'..='9' => DIGITS[*c as usize - '0' as usize],
            '*' => "*",
            '#' => "#",
            ' ' => "ok",
            _ => return None,
        },
        Key::Enter => "ok",
        Key::Escape | Key::Backspace => "back",
        Key::ArrowUp => "up",
        Key::ArrowDown => "down",
        Key::ArrowLeft => "left",
        Key::ArrowRight => "right",
        _ => return None,
    })
}

/// What the user does in one frame.
#[derive(Clone, Debug, PartialEq)]
pub enum Action {
    Key(&'static str, bool),
    Power(bool),
    Screenshot,
    Battery(u8),
    Scale(usize),
    ChooseFirmware,
    ChooseBootloader,
    NewPassport,
    /// Put a card (its image) in the microSD slot, or take it out.
    ChooseSd,
    EjectSd,
    /// The picture the camera sees, or none.
    ChooseCamera,
    CameraOff,
}

type Column<'a> = Ui<'a, state::Open<flex::Layout<f32>>>;

fn text(text: &str, size: f32, colour: Color) -> Text<'_> {
    Text::new(text).style(TextStyle::new().size(size).color(colour))
}

fn rounded(colour: Color, radius: f32) -> Rectangle<'static> {
    Rectangle::new().background(colour).radius(BorderRadius::all(radius))
}

fn background(press: &interact::press::Response, held: bool) -> Rectangle<'static> {
    let colour = if press.active || held {
        PRESSED
    } else if press.hovered {
        HOVER
    } else {
        Color::TRANSPARENT
    };
    rounded(colour, 8.0)
}

/// A name above a row of the panel, in line with the names of the rows.
fn label(panel: &mut Column<'_>, name: &str) {
    panel.child().build(|ui: Ui<'_>| {
        ui.layout(flex::row()).pad(Sides::xy(4.0, 0.0)).child().insert(text(name, 11.0, DIM_TEXT));
    });
}

fn fixed(width: f32, height: f32) -> flex::Item<f32> {
    flex::item().width(Sizing::fixed(width)).height(Sizing::fixed(height))
}

/// A row of the panel with a name: its press.
fn row(panel: &mut Column<'_>, name: &str, held: bool) -> interact::press::Response {
    panel.child().item(flex::item().width(Sizing::grow()).height(Sizing::fixed(36.0))).build(|mut ui: Ui<'_>| {
        let press = ui.interact(interact::press());
        let mut row = ui.layout(flex::row().align(Align::Center)).pad(Sides::xy(10.0, 0.0));
        row.insert(background(&press, held));
        row.child().insert(text(name, 13.0, TEXT));
        press
    })
}

/// A choice between names: the one the user clicks.
fn choice(panel: &mut Column<'_>, name: &str, options: &[&str], current: usize) -> Option<usize> {
    let mut clicked = None;
    panel.child().item(flex::item().width(Sizing::grow())).build(|ui: Ui<'_>| {
        let mut choice = ui.layout(flex::column().gap(4.0).align(Align::Stretch)).pad(Sides::xy(4.0, 0.0));
        choice.child().insert(text(name, 11.0, DIM_TEXT));
        choice.child().item(flex::item().height(Sizing::fixed(28.0))).build(|ui: Ui<'_>| {
            let mut all = ui.layout(flex::row().gap(2.0)).pad(Sides::all(2.0));
            all.insert(rounded(WINDOW, 7.0));
            for (index, option) in options.iter().enumerate() {
                all.child().item(flex::item().grow()).build(|mut ui: Ui<'_>| {
                    if ui.interact(interact::press()).clicked {
                        clicked = Some(index);
                    }
                    let mut one = ui.layout(flex::row().align(Align::Center).justify(Justify::Center));
                    one.insert(rounded(if index == current { CHOSEN } else { Color::TRANSPARENT }, 5.0));
                    one.child().insert(text(option, 12.0, TEXT));
                });
            }
        });
    });
    clicked
}

/// A level from 0 to 100: the level at the pointer while it holds the bar.
fn slider(panel: &mut Column<'_>, name: &str, level: u8) -> Option<u8> {
    let mut chosen = None;
    panel.child().item(flex::item().width(Sizing::grow())).build(|ui: Ui<'_>| {
        let mut slider = ui.layout(flex::column().gap(4.0).align(Align::Stretch)).pad(Sides::xy(4.0, 0.0));
        slider.child().insert(text(name, 11.0, DIM_TEXT));
        slider.child().item(flex::item().height(Sizing::fixed(28.0))).build(|mut ui: Ui<'_>| {
            let press = ui.interact(interact::press());
            if press.active
                && let Some((pointer, bar)) = ui.mouse_position().zip(ui.area())
            {
                let part = (pointer.x - bar.x - 2.0) / (bar.width - 4.0);
                chosen = Some((part.clamp(0.0, 1.0) * 100.0).round() as u8);
            }
            let mut bar = ui.layout(flex::row()).pad(Sides::all(2.0));
            bar.insert(rounded(WINDOW, 7.0));
            for (part, colour) in [(level, CHOSEN), (100 - level, Color::TRANSPARENT)] {
                if part > 0 {
                    bar.child().item(flex::item().grow().weight(f32::from(part))).build(|mut ui: Ui<'_>| {
                        ui.insert(rounded(colour, 5.0));
                    });
                }
            }
        });
    });
    chosen
}

pub struct Face {
    /// The largest scale of the device.
    pub scale: usize,
    /// The pictures of the device, once uploaded: color, mono; and the
    /// colour around each.
    pub skins: Option<[(ImageHandle, Color); 2]>,
    /// The key the pointer holds down.
    pointer_key: Option<&'static str>,
    /// The size of the screen of the Passport, pixels.
    pub screen: (usize, usize),
    /// The picture of the screen, when there is one.
    pub picture: Option<ImageHandle>,
    pub display_on: bool,
    pub battery: u8,
    /// The keys held down, by the pointer or the keyboard.
    pub held: Vec<&'static str>,
    /// The keys held from the keyboard, with the modifiers of their press: a release comes
    /// with the character of the modifiers of its time (Shift+3 gives #, and its release 3
    /// when Shift goes up first).
    typed: Vec<(&'static str, Modifiers)>,
    /// The other characters pressed and not released: their releases are theirs.
    others: Vec<char>,
    pub power_held: bool,
    /// The names of the files of the images, for the panel.
    pub firmware: String,
    pub bootloader: String,
    pub sd: String,
    pub camera: String,
    /// The speed of the emulator: MIPS and ratio to real time.
    pub speed: Option<(f64, f64)>,
}

impl Face {
    pub fn new(scale: usize, screen: (usize, usize)) -> Self {
        Self {
            scale: scale.min(SCALES.len() - 1),
            skins: None,
            pointer_key: None,
            screen,
            picture: None,
            display_on: false,
            battery: 80,
            held: Vec::new(),
            typed: Vec::new(),
            others: Vec::new(),
            power_held: false,
            firmware: String::new(),
            bootloader: String::new(),
            sd: String::new(),
            camera: String::new(),
            speed: None,
        }
    }

    fn skin(&self) -> &'static Skin {
        Skin::for_screen(self.screen)
    }

    /// The size of the Passport at `zoom`.
    fn device_size(&self, zoom: f32) -> (f32, f32) {
        let (width, height) = self.skin().size;
        (width * zoom, height * zoom)
    }

    /// The size of the window at the chosen scale.
    pub fn size(&self) -> (f32, f32) {
        let (width, height) = self.device_size(SCALES[self.scale]);
        (width + PANEL_WIDTH, height)
    }

    /// The largest zoom, up to the chosen scale, that fits the Passport in `room`.
    fn zoom(&self, room: (f32, f32)) -> f32 {
        let (width, height) = self.device_size(1.0);
        SCALES[self.scale].min(room.0 / width).min(room.1 / height).max(0.25)
    }

    /// A key of the keyboard: a key of the Passport, the power button, a screenshot.
    fn keyboard(&mut self, key: KeyInput, actions: &mut Vec<Action>) {
        if key.repeat {
            return;
        }
        let name = key_for(&key.key);
        if let Some(name) = name
            && key.pressed
        {
            self.typed.retain(|(typed, _)| *typed != name);
            self.typed.push((name, key.modifiers));
            self.hold(name, true, actions);
            return;
        }
        if let Some(name) = name
            && self.typed.iter().any(|(typed, _)| *typed == name)
        {
            self.typed.retain(|(typed, _)| *typed != name);
            self.hold(name, false, actions);
            return;
        }
        // the press of a key of the Passport is above: an other character here
        if let Key::Character(c) = key.key {
            let own = self.others.iter().position(|other| *other == c);
            match (key.pressed, own) {
                (true, Some(_)) => {}
                (true, None) => self.others.push(c),
                (false, Some(own)) => _ = self.others.remove(own),
                // The release of a key pressed under another character: with other modifiers,
                // or with AltGr, which is no modifier for Blit on Linux (# is AltGr+3 in France,
                // Spain, Italy, Switzerland and Belgium).
                (false, None) => {
                    let (released, kept) = self
                        .typed
                        .drain(..)
                        .partition(|(typed, modifiers)| *modifiers != key.modifiers || matches!(*typed, "#" | "*"));
                    self.typed = kept;
                    for (typed, _) in released {
                        self.hold(typed, false, actions);
                    }
                }
            }
        }
        if name.is_some() {
            return;
        }
        match key.key {
            Key::Character('p' | 'P') if key.pressed != self.power_held => {
                self.power_held = key.pressed;
                actions.push(Action::Power(key.pressed));
            }
            Key::Character('s' | 'S') if key.pressed => actions.push(Action::Screenshot),
            _ => {}
        }
    }

    fn hold(&mut self, name: &'static str, down: bool, actions: &mut Vec<Action>) {
        let held = self.held.contains(&name);
        if down && !held {
            self.held.push(name);
            actions.push(Action::Key(name, true));
        } else if !down && held {
            self.held.retain(|k| *k != name);
            actions.push(Action::Key(name, false));
        }
    }

    pub fn build(&mut self, ui: Ui<'_>, actions: &mut Vec<Action>) {
        let screen = ui.screen();
        let room = ((screen.width - PANEL_WIDTH).max(1.0), screen.height.max(1.0));
        let mut root = ui.layout(flex::row());
        let key = root.interact(interact::keyboard(|event| match event {
            KeyboardEvent::Key(key) => Some(key),
            KeyboardEvent::Text(_) => None,
        }));
        if let Some(key) = key {
            self.keyboard(key, actions);
        }
        root.insert(Rectangle::new().background(WINDOW));
        root.child()
            .item(flex::item().grow().height(Sizing::grow()))
            .build(|ui: Ui<'_>| self.device(ui, room, actions));
        let panel = flex::item().width(Sizing::fixed(PANEL_WIDTH)).height(Sizing::grow());
        root.child().item(panel).build(|ui: Ui<'_>| self.controls(ui, actions));
    }

    fn device(&mut self, ui: Ui<'_>, room: (f32, f32), actions: &mut Vec<Action>) {
        let skin = self.skin();
        let zoom = self.zoom(room);
        let (width, height) = self.device_size(zoom);
        let (picture, around) = match &self.skins {
            Some(skins) => skins[usize::from(std::ptr::eq(skin, &MONO))].clone(),
            None => return,
        };
        let mut centre = ui.layout(flex::column().align(Align::Center).justify(Justify::Center));
        centre.insert(Rectangle::new().background(around));
        centre.child().item(fixed(width, height)).build(|mut ui: Ui<'_>| {
            let id = ui.id();
            let press = ui.interact(interact::press());
            if press.activated {
                let on = ui.mouse_position().zip(ui.area());
                let key = on
                    .and_then(|(pointer, area)| skin.key_at((pointer.x - area.x) / zoom, (pointer.y - area.y) / zoom));
                if let Some(key) = key {
                    self.pointer_key = Some(key);
                    self.hold(key, true, actions);
                }
            } else if press.deactivated
                && let Some(key) = self.pointer_key.take()
            {
                self.hold(key, false, actions);
            }
            let mut device = ui.layout(flex::column());
            device.insert(Image::new(&picture).fit(ImageFit::Fill).sampling(ImageSampling::Bilinear));
            let place = |[left, top, width, height]: [f32; 4]| {
                absolute::place()
                    .x(left * zoom)
                    .y(top * zoom)
                    .width(absolute::Sizing::fixed(width * zoom))
                    .height(absolute::Sizing::fixed(height * zoom))
            };
            // the screen, sharp at a whole scale
            let sampling = if zoom.fract() == 0.0 { ImageSampling::Nearest } else { ImageSampling::Bilinear };
            let screen = self.picture.clone();
            device.place(id, place(skin.screen)).build(|mut ui: Ui<'_>| {
                ui.insert(Rectangle::new().background(BEZEL));
                if let Some(screen) = &screen {
                    ui.insert(Image::new(screen).fit(ImageFit::Fill).sampling(sampling));
                }
            });
            for name in self.held.clone() {
                if let Some(key) = skin.key_place(name) {
                    device.place(id, place(key)).build(|mut ui: Ui<'_>| {
                        ui.insert(rounded(KEY_DOWN, 8.0 * zoom));
                    });
                }
            }
        });
    }

    fn controls(&mut self, ui: Ui<'_>, actions: &mut Vec<Action>) {
        let mut panel = ui.layout(flex::column().gap(6.0).align(Align::Stretch)).pad(Sides::all(8.0));
        panel.insert(Rectangle::new().background(PANEL));
        label(&mut panel, "Emulator speed");
        let speed = match self.speed {
            Some((mips, ratio)) => format!("{mips:.0} MIPS · {ratio:.2}× real time"),
            None => "…".to_string(),
        };
        panel.child().build(|ui: Ui<'_>| {
            ui.layout(flex::row()).pad(Sides::new().left(10.0).bottom(4.0)).child().insert(text(&speed, 13.0, TEXT));
        });
        let power = row(&mut panel, "Power button (P)", self.power_held);
        if power.activated || power.deactivated {
            self.power_held = power.activated;
            actions.push(Action::Power(power.activated));
        }
        if row(&mut panel, "Screenshot (S)", false).clicked {
            actions.push(Action::Screenshot);
        }
        let battery = format!("Battery {} %", self.battery);
        if let Some(level) = slider(&mut panel, &battery, self.battery)
            && level != self.battery
        {
            self.battery = level;
            actions.push(Action::Battery(level));
        }
        if let Some(scale) = choice(&mut panel, "Scale", &SCALE_NAMES, self.scale)
            && scale != self.scale
        {
            self.scale = scale;
            actions.push(Action::Scale(scale));
        }
        label(&mut panel, "Firmware");
        let firmware = if self.firmware.is_empty() { "Choose…".to_string() } else { self.firmware.clone() };
        if row(&mut panel, &firmware, false).clicked {
            actions.push(Action::ChooseFirmware);
        }
        label(&mut panel, "Bootloader");
        let bootloader = if self.bootloader.is_empty() { "Choose…".to_string() } else { self.bootloader.clone() };
        if row(&mut panel, &bootloader, false).clicked {
            actions.push(Action::ChooseBootloader);
        }
        label(&mut panel, "microSD card");
        if self.sd.is_empty() {
            if row(&mut panel, "Insert…", false).clicked {
                actions.push(Action::ChooseSd);
            }
        } else if row(&mut panel, &format!("Eject {}", self.sd), false).clicked {
            actions.push(Action::EjectSd);
        }
        label(&mut panel, "Camera");
        if self.camera.is_empty() {
            if row(&mut panel, "Show a picture…", false).clicked {
                actions.push(Action::ChooseCamera);
            }
        } else if row(&mut panel, &format!("Off ({})", self.camera), false).clicked {
            actions.push(Action::CameraOff);
        }
        // core-emu makes a new Passport from both images only
        if !self.firmware.is_empty() && !self.bootloader.is_empty() && row(&mut panel, "New Passport", false).clicked {
            actions.push(Action::NewPassport);
        }
        // every key comes from one seed in the state directory
        label(&mut panel, "Test wallets only:");
        label(&mut panel, "never send funds to them");
    }
}

#[cfg(test)]
mod tests {
    use std::time::Duration;

    use blit::input::Input;
    use blit::input::{Modifiers, MouseButton};
    use blit::{FrameInfo, Point, Size, Tree};
    use blit_desktop::GraphicsBackend;
    use blit_gui::image::{ImageData, ImageFormat, ImagePixels};

    use super::*;
    use crate::graphics::{DesktopContext, Graphics};

    struct Bench {
        face: Face,
        context: DesktopContext,
        tree: Tree<DesktopContext>,
    }

    impl Bench {
        fn new(scale: usize) -> Self {
            let face = Face::new(scale, (240, 320));
            let (width, height) = face.size();
            let mut context = DesktopContext::new(Graphics::offscreen(width as u32, height as u32));
            // a test picture: a gradient
            let pixels: Vec<u8> = (0..240 * 320).flat_map(|i| [(i % 240) as u8, (i / 320) as u8, 128, 255]).collect();
            let data = ImageData::new(ImagePixels::Owned(pixels.into()), ImageFormat::Rgba8, 240, 320);
            let picture = context.create_image(data).unwrap();
            let mut bench = Self { face, context, tree: Tree::default() };
            bench.face.picture = Some(picture);
            bench.face.skins = crate::window::upload_skins(&mut bench.context);
            bench.step(Input::None);
            bench
        }

        fn step(&mut self, input: Input<f32>) -> Vec<Action> {
            let (width, height) = self.face.size();
            let info = FrameInfo::new(Size::new(width, height));
            let mut actions = Vec::new();
            let face = &mut self.face;
            self.tree.build(&mut self.context, info, Duration::ZERO, input, |ui: Ui<'_>| face.build(ui, &mut actions));
            self.tree.layout(&mut self.context);
            self.tree.paint(
                &mut self.context,
                |context, area, radius| context.graphics.push_clip(area, radius),
                |context| context.graphics.pop_clip(),
            );
            actions
        }

        fn click(&mut self, x: f32, y: f32) -> Vec<Action> {
            let (position, button, modifiers) = (Point::new(x, y), MouseButton::Primary, Modifiers::NONE);
            [
                Input::MouseMove { position, modifiers },
                Input::MouseDown { position, button, modifiers },
                Input::MouseUp { position, button, modifiers, leave: false },
                Input::None,
            ]
            .into_iter()
            .flat_map(|input| self.step(input))
            .collect()
        }

        /// The window to a PNG file.
        fn picture(&mut self, file: &std::path::Path) {
            self.step(Input::None);
            let (width, height, pixels) = self.context.graphics.offscreen_pixels().unwrap();
            let rgb: Vec<u8> = pixels.iter().flat_map(|p| p.to_be_bytes()[1..].to_vec()).collect();
            let mut encoder = png::Encoder::new(std::fs::File::create(file).unwrap(), width as u32, height as u32);
            encoder.set_color(png::ColorType::Rgb);
            encoder.write_header().unwrap().write_image_data(&rgb).unwrap();
        }
    }

    #[test]
    fn a_click_on_a_key_presses_and_releases_it() {
        // at 1x the picture fills the room at the left of the panel: key 1 of
        // the color picture is at (84, 605), 82 x 70
        let mut bench = Bench::new(0);
        assert_eq!(bench.click(125.0, 640.0), [Action::Key("1", true), Action::Key("1", false)]);
        // ok, the right select key
        assert_eq!(bench.click(304.0, 528.0), [Action::Key("ok", true), Action::Key("ok", false)]);
        // the screen is no key
        assert_eq!(bench.click(200.0, 250.0), []);
    }

    #[test]
    fn the_keyboard_is_the_keypad() {
        let mut bench = Bench::new(1);
        let key = |key, pressed| Input::Key(KeyInput { key, pressed, repeat: false, modifiers: Modifiers::NONE });
        assert_eq!(bench.step(key(Key::Enter, true)), [Action::Key("ok", true)]);
        assert_eq!(bench.step(key(Key::Enter, false)), [Action::Key("ok", false)]);
        assert_eq!(bench.step(key(Key::Character('7'), true)), [Action::Key("7", true)]);
        assert_eq!(bench.step(key(Key::Character('p'), true)), [Action::Power(true)]);
    }

    #[test]
    fn a_key_typed_with_shift_is_released_without_it() {
        let mut bench = Bench::new(1);
        let key =
            |c, pressed, modifiers| Input::Key(KeyInput { key: Key::Character(c), pressed, repeat: false, modifiers });
        // Shift+3, Shift up, then 3 up
        assert_eq!(bench.step(key('#', true, Modifiers::SHIFT)), [Action::Key("#", true)]);
        assert_eq!(bench.step(key('3', false, Modifiers::NONE)), [Action::Key("#", false)]);
        // a French keyboard: Shift+" gives 3
        assert_eq!(bench.step(key('3', true, Modifiers::SHIFT)), [Action::Key("3", true)]);
        assert_eq!(bench.step(key('"', false, Modifiers::NONE)), [Action::Key("3", false)]);
        // a key held with the same modifiers stays down
        assert_eq!(bench.step(key('1', true, Modifiers::NONE)), [Action::Key("1", true)]);
        assert_eq!(bench.step(key('a', false, Modifiers::NONE)), []);
        assert_eq!(bench.step(key('1', false, Modifiers::NONE)), [Action::Key("1", false)]);
    }

    #[test]
    fn a_key_typed_with_altgr_is_released_without_it() {
        let mut bench = Bench::new(1);
        let key =
            |c, pressed, modifiers| Input::Key(KeyInput { key: Key::Character(c), pressed, repeat: false, modifiers });
        // a French keyboard on Linux: AltGr+" gives #, with no modifier for Blit
        assert_eq!(bench.step(key('#', true, Modifiers::NONE)), [Action::Key("#", true)]);
        // another key typed meanwhile, released as itself: # stays down
        assert_eq!(bench.step(key('a', true, Modifiers::NONE)), []);
        assert_eq!(bench.step(key('a', false, Modifiers::NONE)), []);
        // AltGr up, then the key
        assert_eq!(bench.step(key('"', false, Modifiers::NONE)), [Action::Key("#", false)]);
    }

    #[test]
    fn a_small_window_shows_a_smaller_passport() {
        let face = Face::new(2, (240, 320));
        assert_eq!(face.zoom((10_000.0, 10_000.0)), 2.0);
        let (_, height) = face.device_size(1.0);
        assert_eq!(face.zoom((1000.0, height)), 1.0);
        assert!(std::ptr::eq(Skin::for_screen((230, 303)), &MONO));
    }

    /// CORE_LAUNCHER_PICTURE=file.png cargo test: the window to that file.
    #[test]
    fn picture_of_the_window() {
        if let Some(file) = std::env::var_os("CORE_LAUNCHER_PICTURE") {
            let mut bench = Bench::new(0);
            bench.face.speed = Some((84.6, 0.37));
            bench.picture(std::path::Path::new(&file));
        }
    }
}
