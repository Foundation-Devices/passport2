// SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Client of the control mode of core-emu: command lines to the emulator, answers and the frames of
//! the screen from it. `core-emu/src/control.rs` has the messages. Taken from prime-launcher
//! (`launcher/src/rax.rs` of core-emu): the protocol is the same.

use std::collections::VecDeque;
use std::io::{self, Read, Write};
use std::net::Shutdown;
use std::os::unix::net::UnixStream;
use std::sync::mpsc::{self, Sender};
use std::sync::{Arc, Condvar, Mutex};
use std::thread;

const DONE: u8 = b'D';
pub const ERROR: u8 = b'E';
const FRAME: u8 = b'F';
/// The answer of a line with a value (get, peek, a bridge on port 0): done, for the launcher.
const VALUE: u8 = b'V';
/// The speed of the emulator: MIPS and ratio to real time, as text.
const STATS: u8 = b'S';
/// Width, height and the state byte, before the pixels of a frame.
const FRAME_HEAD: usize = 5;
const DISPLAY_ON: u8 = 1;
/// More than a frame of the largest panel.
const MAX_MESSAGE: usize = FRAME_HEAD + 4 * 2048 * 2048;
pub const ENDED: &str = "core-emu does not answer";

/// The answer of a line as core-emu sent it: its kind (done, value or error) and its content.
pub type Answer = (u8, Vec<u8>);

/// The last frame of the emulator.
#[derive(Default)]
struct Latest {
    /// The count of the frames up to this one.
    count: u64,
    display_on: bool,
    /// The size of the panel, from the frame.
    size: (usize, usize),
    /// 4 bytes for each pixel: red, green, blue, and 255.
    pixels: Vec<u8>,
    /// core-emu closed the socket.
    ended: bool,
    /// The last speed of core-emu: MIPS and ratio to real time.
    stats: Option<(f64, f64)>,
}

#[derive(Default)]
struct Panel {
    latest: Mutex<Latest>,
    changed: Condvar,
}

pub struct Link {
    stream: UnixStream,
    /// Where the answer of each line goes, in the order of the lines; none once core-emu ended.
    waiting: Arc<Mutex<Option<VecDeque<Sender<Answer>>>>>,
    panel: Arc<Panel>,
}

/// The frames of the panel, for the window.
pub struct Frames {
    panel: Arc<Panel>,
    seen: u64,
}

fn read_message(stream: &mut UnixStream) -> io::Result<(u8, Vec<u8>)> {
    let mut head = [0; 5];
    stream.read_exact(&mut head)?;
    let length = u32::from_le_bytes([head[1], head[2], head[3], head[4]]) as usize;
    if length > MAX_MESSAGE {
        return Err(io::Error::other("a message of core-emu that is too long"));
    }
    let mut content = vec![0; length];
    stream.read_exact(&mut content)?;
    Ok((head[0], content))
}

/// The width and the height of a frame whose content is complete.
fn frame_size(content: &[u8]) -> Option<(usize, usize)> {
    let head = content.get(..FRAME_HEAD)?;
    let size =
        (usize::from(u16::from_le_bytes([head[0], head[1]])), usize::from(u16::from_le_bytes([head[2], head[3]])));
    (content.len() == FRAME_HEAD + 4 * size.0 * size.1).then_some(size)
}

impl Link {
    /// `stream` is the end of the socket that core-emu got with `--control`.
    pub fn new(stream: UnixStream) -> io::Result<Self> {
        let panel = Arc::new(Panel::default());
        let waiting = Arc::new(Mutex::new(Some(VecDeque::<Sender<Answer>>::new())));
        thread::spawn({
            let (mut stream, waiting, panel) = (stream.try_clone()?, waiting.clone(), panel.clone());
            move || {
                while let Ok((kind, content)) = read_message(&mut stream) {
                    match kind {
                        DONE | VALUE | ERROR => {}
                        STATS => {
                            let text = String::from_utf8_lossy(&content);
                            let mut numbers = text.split_whitespace().filter_map(|n| n.parse::<f64>().ok());
                            if let (Some(mips), Some(ratio)) = (numbers.next(), numbers.next()) {
                                panel.latest.lock().unwrap().stats = Some((mips, ratio));
                            }
                            continue;
                        }
                        FRAME if frame_size(&content).is_some() => {
                            let mut latest = panel.latest.lock().unwrap();
                            latest.count += 1;
                            latest.size = frame_size(&content).unwrap();
                            latest.display_on = content[FRAME_HEAD - 1] & DISPLAY_ON != 0;
                            latest.pixels = content[FRAME_HEAD..].to_vec();
                            panel.changed.notify_all();
                            continue;
                        }
                        _ => break,
                    }
                    let to = waiting.lock().unwrap().as_mut().and_then(VecDeque::pop_front);
                    // No one reads the answer of a line of `send`, or of an asker that is gone.
                    if let Some(to) = to {
                        to.send((kind, content)).ok();
                    }
                }
                *waiting.lock().unwrap() = None;
                panel.latest.lock().unwrap().ended = true;
                panel.changed.notify_all();
            }
        });
        let link = Self { stream, waiting, panel };
        link.run("frames").map_err(io::Error::other)?;
        Ok(link)
    }

    /// Run one command line of core-emu. The error is its text.
    pub fn run(&self, line: &str) -> Result<(), String> {
        self.value(line).map(drop)
    }

    /// Run one command line of core-emu and return its value, as `get NAME` gives it. The error is
    /// its text.
    pub fn value(&self, line: &str) -> Result<String, String> {
        let (to, answer) = mpsc::channel();
        self.forward(line, to).map_err(|_| ENDED)?;
        let (kind, content) = answer.recv().map_err(|_| ENDED)?;
        let text = String::from_utf8_lossy(&content).into_owned();
        if kind == ERROR { Err(text) } else { Ok(text) }
    }

    /// Give one command line to core-emu with no wait for its answer: the answer comes up to 30 ms
    /// later, and the window sends a line for each move of the finger.
    pub fn send(&self, line: &str) -> io::Result<()> {
        self.forward(line, mpsc::channel().0)
    }

    /// Give one command line to core-emu; its answer goes to `to`. An error: core-emu ended.
    pub fn forward(&self, line: &str, to: Sender<Answer>) -> io::Result<()> {
        let mut waiting = self.waiting.lock().unwrap();
        let waiting = waiting.as_mut().ok_or(io::ErrorKind::UnexpectedEof)?;
        writeln!(&self.stream, "{line}")?;
        waiting.push_back(to);
        Ok(())
    }

    /// An error: core-emu ended.
    pub fn display_on(&self) -> io::Result<bool> {
        let latest = self.panel.latest.lock().unwrap();
        if latest.ended {
            return Err(io::ErrorKind::UnexpectedEof.into());
        }
        Ok(latest.display_on)
    }

    /// The last speed core-emu gave: MIPS and ratio to real time.
    pub fn stats(&self) -> Option<(f64, f64)> {
        self.panel.latest.lock().unwrap().stats
    }

    /// Ends core-emu, as the end of the link does (see [`Drop`]).
    pub fn close(&self) {
        self.stream.shutdown(Shutdown::Both).ok();
    }

    pub fn frames(&self) -> Frames {
        Frames { panel: self.panel.clone(), seen: 0 }
    }
}

/// The end of the link ends core-emu: it gets the end of its socket, saves the Passport and
/// stops. The reader of the messages holds a clone of the socket: only a shutdown ends it.
impl Drop for Link {
    fn drop(&mut self) {
        self.close();
    }
}

impl Frames {
    /// The size of the panel of the last frame: 0 before the first one.
    pub fn size(&self) -> (usize, usize) {
        self.panel.latest.lock().unwrap().size
    }

    /// Wait for a new frame and write it to `frame`. An error: core-emu ended.
    pub fn update(&mut self, frame: &mut Vec<u8>) -> io::Result<()> {
        let latest = self.panel.latest.lock().unwrap();
        let latest =
            self.panel.changed.wait_while(latest, |latest| latest.count == self.seen && !latest.ended).unwrap();
        if latest.count == self.seen {
            return Err(io::ErrorKind::UnexpectedEof.into());
        }
        self.seen = latest.count;
        frame.clone_from(&latest.pixels);
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use std::io::{BufRead, BufReader};

    use super::*;

    const SCREEN_WIDTH: usize = 240;
    const SCREEN_HEIGHT: usize = 320;

    fn message(kind: u8, content: &[u8]) -> Vec<u8> {
        [&[kind][..], &(content.len() as u32).to_le_bytes(), content].concat()
    }

    fn frame(display_on: bool, colour: u8) -> Vec<u8> {
        let mut content = vec![0xf0, 0x00, 0x40, 0x01, display_on.into()];
        content.resize(FRAME_HEAD + 4 * SCREEN_WIDTH * SCREEN_HEIGHT, colour);
        message(FRAME, &content)
    }

    /// An emulator that refuses the line "bad", gives a frame for a key press, a value for
    /// "get time" and closes the socket at "quit".
    fn emulator(mut stream: UnixStream) -> thread::JoinHandle<Vec<String>> {
        thread::spawn(move || {
            let mut lines = Vec::new();
            for line in BufReader::new(stream.try_clone().unwrap()).lines() {
                let line = line.unwrap();
                lines.push(line.clone());
                let answer = match line.as_str() {
                    "quit" => break,
                    "bad" => message(ERROR, b"bad command: bad"),
                    "frames" => [message(DONE, &[]), frame(false, 0)].concat(),
                    "speed" => [message(STATS, b"95.2 0.410"), message(DONE, &[])].concat(),
                    "get time" => message(VALUE, b"12.5"),
                    key if key.starts_with("key ok down") => [frame(true, 7), message(DONE, &[])].concat(),
                    _ => message(DONE, &[]),
                };
                // the launcher can be gone, as for core-emu
                if stream.write_all(&answer).is_err() {
                    break;
                }
            }
            lines
        })
    }

    #[test]
    fn the_link_gives_the_answers_and_the_frames_of_the_emulator() {
        let (ours, theirs) = UnixStream::pair().unwrap();
        let emulator = emulator(theirs);
        let link = Link::new(ours).unwrap();
        let mut frames = link.frames();
        let mut pixels = Vec::new();

        frames.update(&mut pixels).unwrap();
        assert_eq!((pixels.len(), pixels[0]), (4 * SCREEN_WIDTH * SCREEN_HEIGHT, 0));
        assert!(!link.display_on().unwrap());
        assert_eq!(link.run("bad"), Err("bad command: bad".to_owned()));

        assert_eq!(link.stats(), None);
        // The answers of the lines with no wait do not go to the next line that waits.
        link.send("key ok down").unwrap();
        link.send("key ok up").unwrap();
        assert_eq!(link.run("battery 50"), Ok(()));
        assert_eq!(link.run("bad"), Err("bad command: bad".to_owned()));
        frames.update(&mut pixels).unwrap();
        assert_eq!(pixels[0], 7);
        assert!(link.display_on().unwrap());

        assert_eq!(link.run("speed"), Ok(()));
        assert_eq!(link.stats(), Some((95.2, 0.41)));
        assert!(link.run("quit").is_err());
        assert!(frames.update(&mut pixels).is_err());
        assert!(link.display_on().is_err());
        let lines = emulator.join().unwrap();
        assert_eq!(lines, ["frames", "bad", "key ok down", "key ok up", "battery 50", "bad", "speed", "quit"]);
    }

    #[test]
    fn each_answer_goes_to_the_asker_of_its_line() {
        let (ours, theirs) = UnixStream::pair().unwrap();
        let emulator = emulator(theirs);
        let link = Link::new(ours).unwrap();
        let (client, answers) = mpsc::channel();
        link.send("key ok down").unwrap();
        link.forward("bad", client.clone()).unwrap();
        assert_eq!(link.run("battery 50"), Ok(()));
        link.forward("get time", client.clone()).unwrap();
        assert_eq!(answers.recv().unwrap(), (ERROR, b"bad command: bad".to_vec()));
        assert_eq!(answers.recv().unwrap(), (VALUE, b"12.5".to_vec()));
        // a line at which core-emu ends, then one after its end: an error each, not a wait
        link.forward("quit", client).unwrap();
        assert!(answers.recv().is_err());
        assert!(link.forward("battery 50", mpsc::channel().0).is_err());
        assert_eq!(emulator.join().unwrap(), ["frames", "key ok down", "bad", "battery 50", "get time", "quit"]);
    }

    #[test]
    fn the_end_of_the_link_closes_the_socket() {
        let (ours, theirs) = UnixStream::pair().unwrap();
        let emulator = emulator(theirs);
        let link = Link::new(ours).unwrap();
        drop(link);
        // the emulator sees the end of its socket with no "quit"
        assert_eq!(emulator.join().unwrap(), ["frames"]);
    }

    #[test]
    fn an_emulator_that_ends_at_its_start_is_an_error() {
        let (ours, theirs) = UnixStream::pair().unwrap();
        drop(theirs);
        assert!(Link::new(ours).is_err());
    }
}
