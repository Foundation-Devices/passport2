// SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

//! The socket of `--listen`: a client gives command lines to core-emu through the window, and gets
//! the answer of each as core-emu sends it (`core-emu/src/control.rs`), and nothing else.

use std::fs::{File, TryLockError};
use std::io::{self, BufRead, BufReader, Read, Write};
use std::os::unix::fs::{DirBuilderExt, FileTypeExt, MetadataExt, OpenOptionsExt, PermissionsExt};
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::{Path, PathBuf};
use std::sync::mpsc::{self, Sender};
use std::thread;

use crate::link::{Answer, ENDED, ERROR};

/// A line of a client, and where its answer goes.
pub type Request = (String, Sender<Answer>);

/// The longest line of core-emu (its `MAX_LINE`): a longer one ends the client, not core-emu.
const MAX_LINE: u64 = 4096;

/// The path of `--listen` while this launcher listens there. Its end removes the socket, then
/// lets another launcher have the path.
pub struct Claim {
    path: PathBuf,
    _lock: File,
}

impl Drop for Claim {
    fn drop(&mut self) {
        std::fs::remove_file(&self.path).ok();
    }
}

/// Listens at `path`, for the user only from the start, in place of a socket that no one listens
/// at: the one of a launcher that was killed. Anything else at `path` stays there, and is an error,
/// as is another launcher that has `path`.
pub fn bind(path: &Path) -> Result<(UnixListener, Claim), String> {
    let error = |e: io::Error| format!("--listen {}: {e}", path.display());
    let lock = lock(path).map_err(error)?;
    let stale = stale(path).map_err(error)?;
    let mut private = path.as_os_str().to_owned();
    private.push(format!(".{}", std::process::id()));
    let private = PathBuf::from(private);
    std::fs::DirBuilder::new().mode(0o700).create(&private).map_err(error)?;
    let listener = publish(&private.join("s"), path, stale);
    std::fs::remove_dir_all(&private).ok();
    Ok((listener.map_err(error)?, Claim { path: path.to_owned(), _lock: lock }))
}

/// The lock of the launchers at `path`, in `path.lock`, which stays: this launcher holds it from
/// its probe of `path` until it removes its socket. Two launchers that both found the same stale
/// socket would both put theirs in its place, and the first to end would remove the other's.
fn lock(path: &Path) -> io::Result<File> {
    let mut name = path.as_os_str().to_owned();
    name.push(".lock");
    let file = File::options().write(true).create(true).truncate(false).mode(0o600).open(PathBuf::from(name))?;
    match file.try_lock() {
        Ok(()) => Ok(file),
        Err(TryLockError::WouldBlock) => Err(io::Error::new(io::ErrorKind::AddrInUse, "another launcher has it")),
        Err(TryLockError::Error(e)) => Err(e),
    }
}

/// The device and inode of the socket at `path` that refuses connections, or none for no file.
fn stale(path: &Path) -> io::Result<Option<(u64, u64)>> {
    let metadata = match std::fs::symlink_metadata(path) {
        Ok(metadata) => metadata,
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(None),
        Err(e) => return Err(e),
    };
    if !metadata.file_type().is_socket() {
        return Err(io::Error::new(io::ErrorKind::AlreadyExists, "not a socket"));
    }
    match UnixStream::connect(path) {
        Ok(_) => Err(io::ErrorKind::AddrInUse.into()),
        Err(e) if e.kind() == io::ErrorKind::ConnectionRefused => Ok(Some((metadata.dev(), metadata.ino()))),
        Err(e) => Err(e),
    }
}

/// Binds `socket`, in a directory of the user's only, then puts it at `path`: where there was no
/// file, or in place of the `stale` socket.
fn publish(socket: &Path, path: &Path, stale: Option<(u64, u64)>) -> io::Result<UnixListener> {
    let listener = UnixListener::bind(socket)?;
    std::fs::set_permissions(socket, std::fs::Permissions::from_mode(0o600))?;
    match stale {
        // a link, unlike a rename, fails when a file came to `path` since the probe
        None => std::fs::hard_link(socket, path)?,
        Some(probed) => {
            let now = std::fs::symlink_metadata(path)?;
            if (now.dev(), now.ino()) != probed {
                return Err(io::Error::new(io::ErrorKind::AddrInUse, "replaced while starting"));
            }
            std::fs::rename(socket, path)?;
        }
    }
    Ok(listener)
}

/// Takes the clients of `listener`: their lines go to the window, which `wake` wakes.
pub fn serve(listener: UnixListener, requests: Sender<Request>, wake: impl Fn() + Clone + Send + 'static) {
    thread::spawn(move || {
        for stream in listener.incoming().flatten() {
            let (requests, wake) = (requests.clone(), wake.clone());
            thread::spawn(move || client(stream, &requests, &wake));
        }
    });
}

fn message(kind: u8, content: &[u8]) -> Vec<u8> {
    [&[kind][..], &(content.len() as u32).to_le_bytes(), content].concat()
}

/// The lines of one client, each after the answer of the one before.
fn client(mut stream: UnixStream, requests: &Sender<Request>, wake: &impl Fn()) -> io::Result<()> {
    let mut reader = BufReader::new(stream.try_clone()?);
    loop {
        let mut line = Vec::new();
        (&mut reader).take(MAX_LINE).read_until(b'\n', &mut line)?;
        if line.pop() != Some(b'\n') {
            return Ok(());
        }
        // a lossy conversion can make the line longer than core-emu takes
        let (kind, content) = match String::from_utf8(line) {
            Ok(line) => {
                let (to, answer) = mpsc::channel();
                requests.send((line, to)).ok();
                wake();
                answer.recv().unwrap_or_else(|_| (ERROR, ENDED.into()))
            }
            Err(_) => (ERROR, b"a line that is not UTF-8".to_vec()),
        };
        stream.write_all(&message(kind, &content))?;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::link::Link;
    use std::sync::{Arc, Barrier};

    fn directory(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("core-launcher-{name}-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn bind_replaces_a_stale_socket_only() {
        let dir = directory("bind");
        let path = dir.join("core.sock");
        // the socket of a launcher that was killed
        drop(UnixListener::bind(&path).unwrap());
        let launcher = bind(&path).unwrap();
        assert_eq!(std::fs::metadata(&path).unwrap().permissions().mode() & 0o777, 0o600);
        // its end removes its socket
        drop(launcher);
        assert!(std::fs::symlink_metadata(&path).is_err());
        // a socket that refuses the probe, as one of another user does, can be live
        let live = UnixListener::bind(&path).unwrap();
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o0)).unwrap();
        assert!(bind(&path).is_err());
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o600)).unwrap();
        assert!(bind(&path).is_err());
        UnixStream::connect(&path).expect("the live socket");
        assert_eq!(std::fs::read_dir(&dir).unwrap().count(), 2, "only the socket and the lock");
        drop(live);
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn a_launcher_that_has_the_path_keeps_it() {
        let dir = directory("lock");
        let path = dir.join("core.sock");
        // a launcher that found the socket of a killed one, and hasn't put its own in its place yet
        drop(UnixListener::bind(&path).unwrap());
        let stale = std::fs::symlink_metadata(&path).unwrap().ino();
        let other = lock(&path).unwrap();
        assert!(bind(&path).is_err());
        assert_eq!(std::fs::symlink_metadata(&path).unwrap().ino(), stale, "the socket the other one found");
        drop(other);
        drop(bind(&path).unwrap());
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn of_two_launchers_that_find_a_stale_socket_one_listens() {
        let dir = directory("race");
        for round in 0..50 {
            // a path of its own: a child that another test forks can hold the lock of the round
            // before for a moment, until it starts its program
            let path = dir.join(format!("core-{round}.sock"));
            // the socket of a launcher that was killed
            drop(UnixListener::bind(&path).unwrap());
            let start = Arc::new(Barrier::new(2));
            let launchers: Vec<_> = (0..2)
                .map(|_| {
                    let (path, start) = (path.clone(), start.clone());
                    thread::spawn(move || {
                        start.wait();
                        bind(&path)
                    })
                })
                .collect();
            let mut listening: Vec<_> = launchers.into_iter().filter_map(|l| l.join().unwrap().ok()).collect();
            assert_eq!(listening.len(), 1, "one launcher listens");
            // the other one has ended
            UnixStream::connect(&path).expect("the socket of the launcher that listens");
            drop(listening.pop());
            assert!(std::fs::symlink_metadata(&path).is_err());
        }
        let _ = std::fs::remove_dir_all(dir);
    }

    /// A core-emu that answers each line with its text, and ends at a line longer than its MAX_LINE.
    fn emulator(mut stream: UnixStream) {
        let mut reader = BufReader::new(stream.try_clone().unwrap());
        thread::spawn(move || {
            loop {
                let mut line = Vec::new();
                (&mut reader).take(MAX_LINE).read_until(b'\n', &mut line).unwrap();
                if line.pop() != Some(b'\n') {
                    break;
                }
                stream.write_all(&message(b'V', &line)).unwrap();
            }
        });
    }

    fn ask(stream: &mut UnixStream, line: &[u8]) -> Answer {
        stream.write_all(&[line, b"\n"].concat()).unwrap();
        let mut head = [0; 5];
        stream.read_exact(&mut head).unwrap();
        let mut content = vec![0; u32::from_le_bytes(head[1..].try_into().unwrap()) as usize];
        stream.read_exact(&mut content).unwrap();
        (head[0], content)
    }

    #[test]
    fn a_line_that_is_not_utf8_goes_no_further_than_the_launcher() {
        let dir = directory("utf8");
        let path = dir.join("core.sock");
        let (listener, _claim) = bind(&path).unwrap();
        let (ours, theirs) = UnixStream::pair().unwrap();
        emulator(theirs);
        let link = Link::new(ours).unwrap();
        let (requests, lines) = mpsc::channel::<Request>();
        serve(listener, requests, || {});
        // the window
        thread::spawn(move || {
            for (line, to) in lines {
                link.forward(&line, to).ok();
            }
        });

        let mut first = UnixStream::connect(&path).unwrap();
        // the longest line, of bytes that a lossy conversion triples
        assert_eq!(ask(&mut first, &[0xFF; MAX_LINE as usize - 1]).0, ERROR);
        assert_eq!(ask(&mut first, b"get time"), (b'V', b"get time".to_vec()));
        let mut second = UnixStream::connect(&path).unwrap();
        assert_eq!(ask(&mut second, b"get camera"), (b'V', b"get camera".to_vec()));
        let _ = std::fs::remove_dir_all(dir);
    }
}
