<!--
SPDX-FileCopyrightText: © 2021 Foundation Devices, Inc. <hello@foundation.xyz>

SPDX-License-Identifier: GPL-3.0-or-later
-->

# Development

This document describes how to develop for Passport.  The instructions below describe how to set up the development environment and build Passport on a system running **Ubuntu 24.04**.  This OS is used for official Passport builds, as well as in the Dockerfile described below which creates reproducible builds. There is also a nix option for development that requires minimal system-wide modifications.

## Setup
In order to build the Passport firmware, you need to:

* Get the source code
* Install the dependencies
* Run the build or sign command

## Contributing
Foundation requires commits to be signed with GPG keys in order to be merged. Follow [Github's guide to commit signature verification](https://docs.github.com/en/authentication/managing-commit-signature-verification) to get started.

### Get the Source Code
The instructions below assume you are installing into your home folder at `~/passport2`.  You can choose
to install to a different folder, and just update command paths appropriately.

    cd ~/
    git clone https://github.com/Foundation-Devices/passport2.git

Foundation requires commits to be linted and to have specific commit messages in order to be merged.

    cp .githooks/* .git/hooks/
    sudo apt install pycodestyle reuse

### Install Dependencies
Several tools are required for building Passport.

### Nix Install
This option allows you to quickly set up a stable development environment quickly with nix. If you aren't developing on NixOS, you can install [Determinate Nix](https://docs.determinate.systems/determinate-nix/).

After installation, navigate to the passport2 directory, and run `nix develop` to enter a devshell. The first run will take some time to download and build dependencies. The devshell can be exited with `exit`.

If you find yourself not in your default shell when running `nix develop`, you may want to run:

```
nix develop -c $SHELL
```

This will start your preferred shell (bash, zsh, etc.) with your personal config intact.

#### Install Rust Toolchain

First install the `rustup` tool from [rustup.rs](https://rustup.rs/).

Then run the following commands:

    rustup default 1.77.1

    # For the simulator. Only if on macOS with an M1 CPU.
    rustup target add aarch64-unknown-none 
    
    rustup target add thumbv7em-none-eabihf
    cargo install cbindgen

#### Cross-Compiler Toolchain
The cross-compiler enables your PC to build code for the STM32H753 MCU used by Passport.  Use the following commands to install and build the cross-compiler and MicroPython tools.

    sudo apt install gcc-arm-none-eabi
    cd ~/passport2
    make -C mpy-cross

#### Autotools
The makefiles used by MicroPython and Passport firmware use Autotools.  Install Autotools and related packages with the following command:

    sudo apt install autotools-dev automake libusb-1.0-0-dev libtool python3-virtualenv libsdl2-dev pkg-config curl

#### OpenOCD - On-Chip Debugger
OpenOCD is used to connect to the STLink V2 debug probe.  Note that this is only required for developers with a special Developer version of the Passport board.  If all you want to do is build the firmware and install it with a Developer Pubkey over microSD, then you do not need to install OpenOCD.

    cd ~/
    git clone --depth 1 --branch v0.12.0 https://github.com/openocd-org/openocd.git
    cd ~/openocd/
    ./bootstrap
    ./configure --enable-stlink
    make
    sudo make install
    sudo cp /usr/local/share/openocd/contrib/60-openocd.rules /etc/udev/rules.d/
    sudo udevadm control --reload
    sudo usermod -aG plugdev <username>
    # Log out or reboot so that group changes take effect

For NixOS users, set the udev rules for OpenOCD by adding the following to your config:

    # Define plugdev group if it doesn't already exist
    users.groups.plugdev = {};
    services.udev.packages = [ pkgs.openocd ];
    users.users.<username>.extraGroups = [ "plugdev" ];
    # Log out or reboot so that group changes take effect

Nix users on other operating systems will need to copy the file from [OpenOCD's Github](https://github.com/openocd-org/openocd/blob/master/contrib/60-openocd.rules) to their relevant udev configuration, and follow the instructions above to reload the udev rules.

## Building Passport Firmware
Passport comes with a set of `Justfile` command scripts.  Using these commands requires that you first install the `just` command runner by either following the instructions at [github.com/casey/just#installation](https://github.com/casey/just#installation) or using 
    
    cargo install just 
    
The image tooling requires Python 3.11 or newer and `Pillow` 13.x:

    pip install 'Pillow>=13.0.0,<14'

`ports/stm32/Justfile` contains all the `just` commands you can run to build firmware for Passport. You'll typically want to be in the `ports/stm32` folder to run these commands.

To build and sign the firmware with a Developer Pubkey, use one of the following commands. Note: you cannot sign with Developer Pubkey until you've completed the [code-signing](https://github.com/Foundation-Devices/passport2/blob/main/DEVELOPMENT.md#code-signing) steps:

    just sign 2.0.4 color
    just sign 2.0.4 mono
    just sign 2.0.4bB color

Note that beta numbers can be added, delimited by a lowercase 'b', followed by the beta number as an uppercase hexidecimal character.

If you just want to build without signing, use one of the following commands:

    just build color
    just build mono

There are other `just` command as well, but most are only useful to developers who have the Developer board with a connection to an STLink V2 debug probe.

    just clean                    # Cleans exisiting compiled binaries
    just flash 2.1.0 color <dev>  # Builds, signs, and flashes firmware to a device using a connected STLink
    just sign-beta 2.1.0 3        # Builds and signs all combinations of color, mono, normal, and dev firmwares, with a beta number

#### Building the Simulator
First, install xterm

    sudo apt install xterm

Next, make sure you are in the simulator folder:

    cd simulator

Then run one of the simulator `just` commands:

    just sim color
    just sim mono


#### Images and Icons
Images live in `ports/stm32/boards/Passport/images/color` and `images/mono` as PNG files named `<NAME>__<FORMAT>.png`, for example `ICON_CASA__CF_INDEXED_2_BIT.png`. The format after the double underscore is the LVGL color format the image is stored in. From `ports/stm32`, run:

    just images

This converts each PNG that is newer than its C file and rewrites `images.h`. It needs LVGL's image converter, [lv_img_conv](https://github.com/lvgl/lv_img_conv), on your `PATH`. The firmware refers to an image by its name, for example `'ICON_CASA'` in an extension's definition.

An icon shown in a menu or a card header, such as an integration's logo on its extension card, follows this specification:

| | Color | Mono |
| --- | --- | --- |
| File | `images/color/ICON_<NAME>__CF_INDEXED_2_BIT.png` | `images/mono/ICON_<NAME>__CF_INDEXED_1_BIT.png` |
| Size | 20 × 20 px | 20 × 20 px |
| Stored as | 4 levels of opacity | 2 levels: transparent or drawn |

- Draw the icon in a single color on a transparent background. Only its transparency is kept: Passport recolors the icon to match the text beside it, such as the card header's text or a menu item's label, which changes when the item is selected.
- The color build keeps 4 levels of opacity and mono keeps 2, so check how the icon's edges look at each.
- On mono, an icon used in the status bar can also have a 22 × 22 px `ICON_<NAME>_BACKGROUND__CF_INDEXED_1_BIT.png`, drawn behind it in the status bar's background color. Without one, the icon sits on a black rounded square.
- An extension card also has its own color, `bg_color` in the extension's definition, set in `modules/styles/colors.py`. The device's display shows colors differently from a computer screen, so the device can use a different value from the simulator: Casa's purple is `0x865EFC` in the simulator and `0x966EFC` on the device.


#### Code Signing
In order to load the files onto the device, they need to first be signed either by two separate keys (for Foundation's official updates), or by a Developer Pubkey if you are signing your own custom builds.  Since you are probably not a developer at Foundation, we'll just describe the process for the Developer Pubkey below.

Foundation developed a tool called `cosign`, which we use internally to double-sign official firmware, and which you can use to sign with a Developer Pubkey.

First, you need to build the `cosign` tool and copy it somewhere in your `PATH`:

    sudo apt install libssl-dev
    cd ports/stm32/boards/Passport/tools/cosign
    make
    cp x86/release/cosign ~/.local/bin   # You can run `echo $PATH` to see the list of possible places you can put this file

If you don't already have an openssl key, return to the repo root directory (e.g. `~/passport2`) and generate a Pubkey using `tools/genkeys.sh`. This takes a key number as an argument.

    ./tools/genkeys.sh 1

Now, move the keys into `~/bin/keys/`, or look ahead a few steps for instructions on setting a custom `cosign_keypath`. Create the directory if it doesn't exist yet. If you already have keys here for another use, make sure not to overwrite them. Make sure not to commit these keys in the git repo.

    mkdir -p ~/bin/keys
    mv tools/1.pem ~/bin/keys/user.pem
    mv tools/1-pub.bin ~/bin/keys/user-pub.bin
    mv tools/1-pub.pem ~/bin/keys/user-pub.pem

Next, save `user-pub.bin` to a microSD card, and upload it to the passport by inserting the microSD, going to the leftmost settings page, and selecting Advanced -> Developer Pubkey -> Install Pubkey, then selecting user-pub.bin.

Next you need to sign the firmware and give it a version number.  Once signed, `cosign` will output a filename of the format `v2.0.3-passport.bin`, but with the version number
replaced with whatever you specified.  Note that you need to tell `cosign` whether you are signing for a `mono` (Founder's Edition) Passport or a `color` (Batch 2 onward) Passport.

    cosign -f build-Passport/firmware-COLOR.bin -k mykeys/user-pub.pem -t color -v 2.0.3

or

    cosign -f build-Passport/firmware-MONO.bin -k mykeys/user-pub.pem -t mono -v 2.0.3

Note that the `Justfile` in `ports/stm32` contains a `just sign` command that you can use just by placing your private key in `~/bin/keys/user.pem`.  Alternatively, you can
customize the location by setting `cosign_keypath` at the top of the `Justfile`.

    just sign 2.0.3 color

You can also print the contents of the firmware header with the following command:

    cosign -f build-Passport/firmware-signed-signed.bin -p -t color

The signed firmware can be put onto a microSD card and installed on Passport.  You just need to upload the corresponding Developer Pubkey first.

#### Building the Bootloader
To build the bootloader for a reproducibility check, go to the repo root folder:

    cd ~/passport2

Then run one of the following commands to build the corresponding bootloader:

    just build-bootloader color
    just build-bootloader mono

Please note that building the mono bootloader is not yet supported in this repository.  If you need to build it, please follow the instructions at:

https://github.com/Foundation-Devices/passport-firmware
