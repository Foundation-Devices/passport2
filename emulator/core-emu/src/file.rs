// SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

//! The files of the state directory.

use std::io::Write;
use std::os::unix::fs::{OpenOptionsExt, PermissionsExt};
use std::path::Path;

pub fn read(path: &Path) -> Result<Vec<u8>, String> {
    std::fs::read(path).map_err(|e| format!("{}: {e}", path.display()))
}

/// Writes a new file then renames it over `path`: a crash or a kill does not
/// leave half a memory. The file is the user's only: the state holds keys.
pub fn write(path: &Path, bytes: &[u8]) -> Result<(), String> {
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
    drop(file);
    std::fs::rename(&temporary, path).map_err(|e| format!("{}: {e}", path.display()))
}
