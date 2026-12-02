// SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

//! The control mode: a program at the other end of a socket gives the inputs
//! of the Passport and gets the frames of its screen. core-launcher is such a
//! program. The protocol is the one of prime-rax (its `src/client.rs`), so
//! the clients of one work with the other.
//!
//! The client sends lines: the commands of a script (see [`crate::script`]),
//! `frames`, `get NAME` and `quit`. Each line gets one answer once its
//! commands ran. A message of the emulator is one byte for its kind, the
//! length of its content (4 bytes, little endian) and the content:
//!
//! - `D`: the line is done. No content.
//! - `E`: the line is refused. The content is the reason.
//! - `V`: the answer to `get` or `peek`, as text.
//! - `F`: a frame. Width and height (2 bytes each, little endian), a state
//!   byte (1: the display is on), then 4 bytes for each pixel: red, green,
//!   blue, 255. After `frames`, the client gets the frame of now and then one
//!   frame at each change of the screen, at most one each 33 ms.
//! - `S`: the speed of the emulator over the last second, as text: millions
//!   of instructions of the core per second of the host, then seconds of
//!   virtual time per second of the host (1 is real time). After `frames`,
//!   one each second.

use std::io::{BufRead, BufReader, Read, Write};
use std::os::fd::{FromRawFd, OwnedFd, RawFd};
use std::os::unix::net::UnixStream;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{Receiver, Sender};
use std::time::{Duration, Instant};

const DONE: u8 = b'D';
const ERROR: u8 = b'E';
const FRAME: u8 = b'F';
const VALUE: u8 = b'V';
const STATS: u8 = b'S';
pub const DISPLAY_ON: u8 = 1;
const FRAME_TIME: Duration = Duration::from_millis(33);
/// A client that sends no end of line must not fill the memory.
const MAX_LINE: u64 = 4096;
const STANDARD_DESCRIPTORS: RawFd = 3;

/// A picture of the screen: 0x00RRGGBB for each pixel, row after row.
#[derive(Clone, PartialEq, Eq)]
pub struct Frame {
    pub width: usize,
    pub height: usize,
    pub state: u8,
    pub pixels: Vec<u32>,
}

pub struct Client {
    pub lines: Receiver<String>,
    messages: Sender<Vec<u8>>,
    gone: Arc<AtomicBool>,
    /// The writer still has a frame: the client reads slower than the screen changes.
    frame_in_flight: Arc<AtomicBool>,
    frames: bool,
    next_frame: Instant,
    sent: Option<Frame>,
}

impl Client {
    /// `descriptor` is a connected socket that this process got from its parent.
    pub fn new(descriptor: RawFd) -> Result<Self, String> {
        if descriptor < STANDARD_DESCRIPTORS {
            return Err("--control needs the descriptor of a socket, above 2".into());
        }
        // SAFETY: no other part of this process has the descriptor of the command line.
        let stream = UnixStream::from(unsafe { OwnedFd::from_raw_fd(descriptor) });
        stream.peer_addr().map_err(|e| format!("--control {descriptor} is not a connected socket: {e}"))?;
        Self::from_stream(stream)
    }

    pub fn from_stream(mut stream: UnixStream) -> Result<Self, String> {
        let reader = stream.try_clone().map_err(|e| format!("control socket: {e}"))?;
        let gone = Arc::new(AtomicBool::new(false));
        let (line_sender, lines) = std::sync::mpsc::channel();
        std::thread::spawn({
            let gone = gone.clone();
            move || {
                let mut reader = BufReader::new(reader);
                loop {
                    let mut line = Vec::new();
                    let read = (&mut reader).take(MAX_LINE).read_until(b'\n', &mut line);
                    if read.is_err() || line.pop() != Some(b'\n') {
                        break;
                    }
                    if line_sender.send(String::from_utf8_lossy(&line).into_owned()).is_err() {
                        break;
                    }
                }
                gone.store(true, Ordering::Relaxed);
            }
        });

        let frame_in_flight = Arc::new(AtomicBool::new(false));
        let (messages, message_receiver) = std::sync::mpsc::channel::<Vec<u8>>();
        // A write waits for a slow client: it must not stop the guest.
        std::thread::spawn({
            let frame_in_flight = frame_in_flight.clone();
            move || {
                for message in message_receiver {
                    if stream.write_all(&message).is_err() {
                        break;
                    }
                    if message[0] == FRAME {
                        frame_in_flight.store(false, Ordering::Relaxed);
                    }
                }
            }
        });
        Ok(Client { lines, messages, gone, frame_in_flight, frames: false, next_frame: Instant::now(), sent: None })
    }

    pub fn is_gone(&self) -> bool {
        self.gone.load(Ordering::Relaxed)
    }

    fn send(&self, kind: u8, content: &[u8]) {
        let mut message = vec![kind];
        message.extend((content.len() as u32).to_le_bytes());
        message.extend(content);
        // The writer ends when the client is gone.
        self.messages.send(message).ok();
    }

    pub fn done(&self) {
        self.send(DONE, &[]);
    }

    pub fn refuse(&self, reason: &str) {
        self.send(ERROR, reason.as_bytes());
    }

    pub fn value(&self, text: &str) {
        self.send(VALUE, text.as_bytes());
    }

    /// The speed of the emulator, for a client that asked for the frames.
    pub fn stats(&self, mips: f64, ratio: f64) {
        if self.frames {
            self.send(STATS, format!("{mips:.1} {ratio:.3}").as_bytes());
        }
    }

    pub fn subscribe(&mut self) {
        self.frames = true;
        self.sent = None;
        self.done();
    }

    /// Whether it is time to look at the screen for the client.
    pub fn wants_frame(&self) -> bool {
        self.frames && Instant::now() >= self.next_frame && !self.frame_in_flight.load(Ordering::Relaxed)
    }

    /// Sends `frame` if it differs from the last one sent.
    pub fn offer(&mut self, frame: Frame) {
        self.next_frame = Instant::now() + FRAME_TIME;
        if self.sent.as_ref() == Some(&frame) {
            return;
        }
        let mut content = Vec::with_capacity(5 + frame.pixels.len() * 4);
        content.extend((frame.width as u16).to_le_bytes());
        content.extend((frame.height as u16).to_le_bytes());
        content.push(frame.state);
        for pixel in &frame.pixels {
            let [_, red, green, blue] = pixel.to_be_bytes();
            content.extend([red, green, blue, 255]);
        }
        self.frame_in_flight.store(true, Ordering::Relaxed);
        self.send(FRAME, &content);
        self.sent = Some(frame);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn message(stream: &mut UnixStream) -> (u8, Vec<u8>) {
        let mut head = [0u8; 5];
        stream.read_exact(&mut head).unwrap();
        let mut content = vec![0; u32::from_le_bytes(head[1..].try_into().unwrap()) as usize];
        stream.read_exact(&mut content).unwrap();
        (head[0], content)
    }

    #[test]
    fn lines_in_messages_out() {
        let (mut ours, theirs) = UnixStream::pair().unwrap();
        let mut client = Client::from_stream(theirs).unwrap();
        ours.write_all(b"frames\n").unwrap();
        assert_eq!(client.lines.recv().unwrap(), "frames");
        client.subscribe();
        assert_eq!(message(&mut ours), (DONE, vec![]));
        assert!(client.wants_frame());
        client.offer(Frame { width: 2, height: 1, state: DISPLAY_ON, pixels: vec![0x123456, 0xFFFFFF] });
        let (kind, content) = message(&mut ours);
        assert_eq!(kind, FRAME);
        assert_eq!(content, [2, 0, 1, 0, 1, 0x12, 0x34, 0x56, 255, 255, 255, 255, 255]);
        client.refuse("no");
        assert_eq!(message(&mut ours), (ERROR, b"no".to_vec()));
        client.stats(123.45, 0.3333);
        assert_eq!(message(&mut ours), (STATS, b"123.5 0.333".to_vec()));
    }

    #[test]
    fn no_speed_before_the_frames() {
        let (mut ours, theirs) = UnixStream::pair().unwrap();
        let client = Client::from_stream(theirs).unwrap();
        client.stats(1.0, 1.0);
        client.done();
        assert_eq!(message(&mut ours), (DONE, vec![]), "the speed was not sent");
    }
}
