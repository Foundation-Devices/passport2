// SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

//! The socket of `--listen`: a client gives command lines to core-emu through the window, and gets
//! the answer of each as core-emu sends it (`core-emu/src/control.rs`), and nothing else.

use std::io::{self, BufRead, BufReader, Read, Write};
use std::os::unix::fs::{FileTypeExt, PermissionsExt};
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::Path;
use std::sync::mpsc::{self, Sender};
use std::thread;

use blit_desktop::EventLoopProxy;

use crate::link::{Answer, ENDED, ERROR};

/// A line of a client, and where its answer goes.
pub type Request = (String, Sender<Answer>);

/// The longest line of core-emu (its `MAX_LINE`): a longer one ends the client, not core-emu.
const MAX_LINE: u64 = 4096;

/// Listens at `path`, for the user only, in place of a socket that no one listens at: the one of a
/// launcher that was killed.
pub fn bind(path: &Path) -> Result<UnixListener, String> {
    let error = |e: io::Error| format!("--listen {}: {e}", path.display());
    let socket = std::fs::symlink_metadata(path).is_ok_and(|m| m.file_type().is_socket());
    if socket && UnixStream::connect(path).is_err() {
        std::fs::remove_file(path).map_err(error)?;
    }
    let listener = UnixListener::bind(path).map_err(error)?;
    std::fs::set_permissions(path, std::fs::Permissions::from_mode(0o600)).map_err(error)?;
    Ok(listener)
}

/// Takes the clients of `listener`: their lines go to the window, which `wake` wakes.
pub fn serve(listener: UnixListener, requests: Sender<Request>, wake: EventLoopProxy<()>) {
    thread::spawn(move || {
        for stream in listener.incoming().flatten() {
            let (requests, wake) = (requests.clone(), wake.clone());
            thread::spawn(move || client(stream, &requests, &wake));
        }
    });
}

/// The lines of one client, each after the answer of the one before.
fn client(mut stream: UnixStream, requests: &Sender<Request>, wake: &EventLoopProxy<()>) -> io::Result<()> {
    let mut reader = BufReader::new(stream.try_clone()?);
    loop {
        let mut line = Vec::new();
        (&mut reader).take(MAX_LINE).read_until(b'\n', &mut line)?;
        if line.pop() != Some(b'\n') {
            return Ok(());
        }
        let (to, answer) = mpsc::channel();
        requests.send((String::from_utf8_lossy(&line).into_owned(), to)).ok();
        wake.send_event(()).ok();
        let (kind, content) = answer.recv().unwrap_or_else(|_| (ERROR, ENDED.into()));
        stream.write_all(&[&[kind][..], &(content.len() as u32).to_le_bytes(), &content].concat())?;
    }
}
