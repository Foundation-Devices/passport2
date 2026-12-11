// SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

//! The files of the state directory.

use std::io::Write;
use std::os::unix::fs::{OpenOptionsExt, PermissionsExt};
use std::path::{Path, PathBuf};

pub fn read(path: &Path) -> Result<Vec<u8>, String> {
    std::fs::read(path).map_err(|e| format!("{}: {e}", path.display()))
}

/// Writes a new file then renames it over `path`: a crash or a kill does not
/// leave half a memory.
pub fn write(path: &Path, bytes: &[u8]) -> Result<(), String> {
    stage(path, bytes)?.commit()
}

/// A new file beside the one it replaces, until `commit`.
pub struct Staged {
    temporary: PathBuf,
    path: PathBuf,
}

/// Writes `bytes` to a new file beside `path`, `path` untouched: several files
/// written first, then committed back to back, change together. The file is
/// the user's only: the state holds keys.
pub fn stage(path: &Path, bytes: &[u8]) -> Result<Staged, String> {
    let temporary = path.with_extension("new");
    let error = |e: std::io::Error| format!("{}: {e}", temporary.display());
    let mut file = std::fs::OpenOptions::new()
        .write(true)
        .create(true)
        .truncate(true)
        .mode(0o600)
        .open(&temporary)
        .map_err(error)?;
    // the mode of a file left by a kill
    file.set_permissions(std::fs::Permissions::from_mode(0o600)).map_err(error)?;
    file.write_all(bytes).map_err(error)?;
    Ok(Staged { temporary, path: path.to_path_buf() })
}

impl Staged {
    /// Renames the new file over the one it replaces.
    pub fn commit(self) -> Result<(), String> {
        std::fs::rename(&self.temporary, &self.path).map_err(|e| format!("{}: {e}", self.path.display()))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_staged_file_replaces_the_old_one_at_its_commit_only() {
        let dir = std::env::temp_dir().join(format!("core-emu-file-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("se.bin");
        write(&path, b"old").unwrap();
        let staged = stage(&path, b"new").unwrap();
        assert_eq!(read(&path).unwrap(), b"old");
        staged.commit().unwrap();
        assert_eq!(read(&path).unwrap(), b"new");
        assert!(!path.with_extension("new").exists());
        let mode = std::fs::metadata(&path).unwrap().permissions().mode() & 0o777;
        assert_eq!(mode, 0o600);
        let _ = std::fs::remove_dir_all(dir);
    }
}
