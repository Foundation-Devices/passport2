// SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

//! The start of core-emu: its command line, from the options of the launcher
//! and then from the choices of the window, for each new start.

use std::os::unix::net::UnixStream;
use std::path::PathBuf;
use std::process::{Child, Command};

use command_fds::{CommandFdExt, FdMapping};

use crate::link::Link;

/// What the user chose that needs a new start of core-emu.
pub enum Restart {
    Firmware(PathBuf),
    Bootloader(PathBuf),
    NewPassport,
}

pub struct Emu {
    /// core-emu itself.
    pub program: PathBuf,
    pub firmware: Option<PathBuf>,
    pub bootloader: Option<PathBuf>,
    pub screen: Option<String>,
    pub state: Option<PathBuf>,
    /// Delete the Passport of the state directory first: at the next start only.
    pub fresh: bool,
    pub seed: Option<u64>,
    pub user_pubkey: Option<PathBuf>,
    pub battery: u8,
    pub sd: Option<PathBuf>,
    pub camera: Option<PathBuf>,
}

/// The variables of the options that the launcher gives core-emu as flags: core-emu does not
/// see them, or an ejected card would come back at the next start. The others (`CORE_EMU_LOG`)
/// still reach it.
const OPTIONS: [&str; 9] = [
    "CORE_EMU_FIRMWARE",
    "CORE_EMU_BOOTLOADER",
    "CORE_EMU_SCREEN",
    "CORE_EMU_STATE",
    "CORE_EMU_SEED",
    "CORE_EMU_USER_PUBKEY",
    "CORE_EMU_BATTERY",
    "CORE_EMU_SD",
    "CORE_EMU_CAMERA",
];

impl Emu {
    /// The command line of core-emu, for the control socket at its descriptor 3.
    fn command(&self) -> Command {
        let mut command = Command::new(&self.program);
        for name in OPTIONS {
            command.env_remove(name);
        }
        let files = [
            ("--firmware", &self.firmware),
            ("--bootloader", &self.bootloader),
            ("--state", &self.state),
            ("--user-pubkey", &self.user_pubkey),
            ("--sd", &self.sd),
            ("--camera", &self.camera),
        ];
        for (flag, value) in files {
            if let Some(value) = value {
                command.arg(flag).arg(value);
            }
        }
        if let Some(screen) = &self.screen {
            command.arg("--screen").arg(screen);
        }
        if self.fresh {
            command.arg("--fresh");
        }
        if let Some(seed) = self.seed {
            command.arg("--seed").arg(seed.to_string());
        }
        command.arg("--battery").arg(self.battery.to_string()).arg("--control").arg("3");
        command
    }

    /// Starts core-emu with one end of a new socket (`--control 3`): core-emu and the link to it
    /// at the other end, once core-emu has answered.
    pub fn start(&mut self) -> Result<(Child, Link), String> {
        let (ours, theirs) = UnixStream::pair().map_err(|e| e.to_string())?;
        let mut child = {
            // The command keeps `theirs` open while it lives: it ends right after the spawn,
            // for `ours` to see the end of core-emu.
            let mut command = self.command();
            command
                .fd_mappings(vec![FdMapping { parent_fd: theirs.into(), child_fd: 3 }])
                .map_err(|e| e.to_string())?;
            command.spawn().map_err(|e| format!("{}: {e}", self.program.display()))?
        };
        self.fresh = false;
        match Link::new(ours) {
            Ok(link) => Ok((child, link)),
            Err(e) => {
                let _ = child.wait();
                Err(format!("core-emu ended at its start: {e}"))
            }
        }
    }
}

impl Emu {
    /// Ends the core-emu of `child` and `link`, then starts a new one with the choice of the
    /// user. The running one ends first: it saves the Passport that the new one reads. A
    /// firmware or a bootloader that the new one refuses leaves the Passport as it was; a new
    /// Passport that does not start is an error, as the one before is gone.
    pub fn restart(&mut self, restart: Restart, child: &mut Child, link: &mut Link) -> Result<(), String> {
        let before = (self.firmware.clone(), self.bootloader.clone());
        let new_passport = matches!(restart, Restart::NewPassport);
        match restart {
            Restart::Firmware(path) => self.firmware = Some(path),
            Restart::Bootloader(path) => self.bootloader = Some(path),
            Restart::NewPassport => self.fresh = true,
        }
        link.close();
        let _ = child.wait();
        let started = match self.start() {
            Err(e) if !new_passport => {
                println!("core-launcher: {e}: the Passport starts again as it was");
                (self.firmware, self.bootloader) = before;
                self.start()
            }
            started => started,
        };
        (*child, *link) = started?;
        Ok(())
    }
}

/// The name of a file, for the panel.
pub fn file_name(path: &Option<PathBuf>) -> String {
    path.as_ref().and_then(|p| p.file_name()).map(|n| n.to_string_lossy().into_owned()).unwrap_or_default()
}

#[cfg(test)]
mod tests {
    use std::os::unix::fs::PermissionsExt;
    use std::path::Path;

    use super::*;

    /// A core-emu that writes its starts and its ends to `log`, refuses the firmware "bad",
    /// answers the first line and ends at the end of its socket.
    fn fake(dir: &Path, log: &Path) -> Emu {
        let program = dir.join("core-emu");
        let script = format!(
            "#!/bin/sh\n\
             echo \"start $*\" >> {log}\n\
             if [ \"$2\" = bad ]; then exit 1; fi\n\
             read line <&3\n\
             printf 'D\\000\\000\\000\\000' >&3\n\
             cat <&3 > /dev/null\n\
             echo end >> {log}\n",
            log = log.display()
        );
        std::fs::write(&program, script).unwrap();
        std::fs::set_permissions(&program, std::fs::Permissions::from_mode(0o755)).unwrap();
        Emu { fresh: true, ..emu(program) }
    }

    fn emu(program: PathBuf) -> Emu {
        Emu {
            program,
            firmware: Some("good".into()),
            bootloader: None,
            screen: None,
            state: None,
            fresh: false,
            seed: None,
            user_pubkey: None,
            battery: 80,
            sd: None,
            camera: None,
        }
    }

    #[test]
    fn a_new_start_comes_after_the_end_of_the_running_one() {
        let dir = std::env::temp_dir().join(format!("core-launcher-emu-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let log = dir.join("log");
        let _ = std::fs::remove_file(&log);
        let mut emu = fake(&dir, &log);
        let (mut child, mut link) = emu.start().unwrap();
        // a firmware core-emu refuses: the one before, again
        emu.restart(Restart::Firmware("bad".into()), &mut child, &mut link).unwrap();
        assert_eq!(emu.firmware, Some("good".into()));
        emu.restart(Restart::NewPassport, &mut child, &mut link).unwrap();
        drop(link);
        assert!(child.wait().unwrap().success());
        let log = std::fs::read_to_string(&log).unwrap();
        let expected = [
            "start --firmware good --fresh --battery 80 --control 3",
            "end",
            "start --firmware bad --battery 80 --control 3",
            "start --firmware good --battery 80 --control 3",
            "end",
            "start --firmware good --fresh --battery 80 --control 3",
            "end",
        ];
        assert_eq!(log.lines().collect::<Vec<_>>(), expected);
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn core_emu_takes_the_options_of_the_launcher_from_its_flags_only() {
        let command = emu("core-emu".into()).command();
        let removed: Vec<_> = command.get_envs().filter(|(_, value)| value.is_none()).map(|(name, _)| name).collect();
        assert!(removed.contains(&std::ffi::OsStr::new("CORE_EMU_SD")), "an ejected card stays out");
        assert!(removed.contains(&std::ffi::OsStr::new("CORE_EMU_CAMERA")));
        assert!(!removed.contains(&std::ffi::OsStr::new("CORE_EMU_LOG")));
        assert!(!command.get_args().any(|arg| arg == "--sd"));
    }
}
