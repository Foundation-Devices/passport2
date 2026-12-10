// SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

//! The drawing of the window: blit's CPU renderer in a window, or the same
//! renderer into memory for the tests. One type for both, so the face builds
//! the same `Ui` everywhere (as bltium's `graphics.rs`).

use std::sync::Arc;
use std::time::Instant;

use blit::{LogicalRect, Paint};
use blit_cpu::{PixelBuffer, RendererConfig, VecBuffer, Xrgb8888};
use blit_desktop::{GraphicsBackend, GraphicsError, cpu};
use blit_gui::image::{ImageData, ImageHandle};
use blit_gui::style::BorderRadius;
use blit_gui::text::TextSystem;
use blit_profile::FrameProfiler;
use winit::dpi::PhysicalSize;
use winit::window::Window;

pub type DesktopContext = blit_desktop::DesktopContext<Graphics>;
pub type Ui<'a, S = blit::state::Build> = blit::Ui<'a, DesktopContext, S>;

/// The framebuffer of the tests.
pub type Offscreen = blit_cpu::Renderer<VecBuffer<Xrgb8888>>;

pub enum Graphics {
    Window(cpu::Backend),
    // the tests draw into memory
    #[cfg_attr(not(test), allow(dead_code))]
    Offscreen(Offscreen),
}

/// The text of the window: the sans serif fonts of this computer.
pub fn text() -> blit_text_parley::Backend {
    blit_text_parley::Backend::default()
}

impl Graphics {
    pub fn window() -> Self {
        Graphics::Window(cpu::Backend::new(text(), cpu::Config::default()))
    }

    /// Draws into memory at a scale factor of 1.
    #[cfg_attr(not(test), allow(dead_code))]
    pub fn offscreen(width: u32, height: u32) -> Self {
        let mut renderer = Offscreen::new(
            VecBuffer::new(width as usize, height as usize),
            Box::new(text()),
            RendererConfig::default(),
        );
        renderer.set_scale(1.0);
        Graphics::Offscreen(renderer)
    }

    /// The picture of the tests: 0x00RRGGBB, row after row.
    #[cfg_attr(not(test), allow(dead_code))]
    pub fn offscreen_pixels(&mut self) -> Option<(usize, usize, Vec<u32>)> {
        match self {
            Graphics::Offscreen(renderer) => {
                renderer.render(0);
                let buffer = renderer.buffer();
                Some((buffer.width(), buffer.height(), buffer.pixels().iter().map(|p| p.raw()).collect()))
            }
            Graphics::Window(_) => None,
        }
    }
}

macro_rules! dispatch {
    ($self:expr, $backend:ident => $body:expr) => {
        match $self {
            Graphics::Window($backend) => $body,
            Graphics::Offscreen($backend) => $body,
        }
    };
}

impl blit::Context for Graphics {
    type Scalar = f32;
}

impl blit::HasFrameStore for Graphics {
    fn store(&self) -> &blit::FrameStore {
        dispatch!(self, backend => backend.store())
    }

    fn store_mut(&mut self) -> blit::FrameStoreMut<'_> {
        dispatch!(self, backend => backend.store_mut())
    }
}

impl blit_gui::Context for Graphics {
    fn text(&mut self) -> &mut dyn TextSystem {
        dispatch!(self, backend => blit_gui::Context::text(backend))
    }
}

impl<T> Paint<T> for Graphics
where
    cpu::Backend: Paint<T>,
    Offscreen: Paint<T>,
{
    fn paint(&mut self, area: LogicalRect, command: &T) {
        dispatch!(self, backend => backend.paint(area, command))
    }
}

impl GraphicsBackend for Graphics {
    fn create_image(&mut self, data: ImageData) -> Result<ImageHandle, GraphicsError> {
        match self {
            Graphics::Window(backend) => backend.create_image(data),
            Graphics::Offscreen(renderer) => Ok(renderer.create_image(data)),
        }
    }

    fn resume(&mut self, window: Arc<Window>) -> Result<(), GraphicsError> {
        match self {
            Graphics::Window(backend) => {
                // WSLg's compositor crashes on winit's client-side frame (microsoft/wslg#1386).
                if std::path::Path::new("/mnt/wslg").is_dir() {
                    window.set_decorations(false);
                }
                backend.resume(window)
            }
            Graphics::Offscreen(_) => Ok(()),
        }
    }

    fn suspend(&mut self) {
        if let Graphics::Window(backend) = self {
            backend.suspend()
        }
    }

    fn resize(&mut self, size: PhysicalSize<u32>) -> Result<(), GraphicsError> {
        match self {
            Graphics::Window(backend) => backend.resize(size),
            Graphics::Offscreen(_) => Ok(()),
        }
    }

    fn set_scale(&mut self, scale: f32) {
        dispatch!(self, backend => backend.set_scale(scale))
    }

    fn push_clip(&mut self, area: LogicalRect, radius: BorderRadius) {
        dispatch!(self, backend => backend.push_clip(area, radius))
    }

    fn pop_clip(&mut self) {
        dispatch!(self, backend => backend.pop_clip())
    }

    fn register_profiler(&mut self, profiler: &mut FrameProfiler) {
        if let Graphics::Window(backend) = self {
            backend.register_profiler(profiler)
        }
    }

    fn reset_frame(&mut self) {
        dispatch!(self, backend => backend.reset_frame())
    }

    fn render(&mut self, profiler: &mut FrameProfiler, started_at: Instant) -> Result<bool, GraphicsError> {
        match self {
            Graphics::Window(backend) => backend.render(profiler, started_at),
            Graphics::Offscreen(renderer) => {
                renderer.render(0);
                Ok(true)
            }
        }
    }
}
