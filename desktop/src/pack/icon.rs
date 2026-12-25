//! One picture in the sizes and the files each system wants.
use image::{DynamicImage, ImageFormat, imageops::FilterType};
use std::io::Cursor;

pub struct Icon(DynamicImage);

/// A square PNG picture of at least 256 pixels a side.
pub fn read(bytes: &[u8]) -> Option<Icon> {
    let mut reader = image::ImageReader::with_format(Cursor::new(bytes), ImageFormat::Png);
    let mut limits = image::Limits::default();
    limits.max_image_width = Some(4096);
    limits.max_image_height = Some(4096);
    reader.limits(limits);
    let image = reader.decode().ok()?;
    let sound = image.width() == image.height() && image.width() >= 256;
    sound.then_some(Icon(image))
}

impl Icon {
    pub fn png(&self, side: u32) -> Result<Vec<u8>, String> {
        let mut bytes = Cursor::new(vec![]);
        self.0
            .resize_exact(side, side, FilterType::Lanczos3)
            .to_rgba8()
            .write_to(&mut bytes, ImageFormat::Png)
            .map_err(|error| error.to_string())?;
        Ok(bytes.into_inner())
    }

    /// Those that Windows picks from, each with its side.
    pub fn sizes(&self) -> Result<Vec<(u32, Vec<u8>)>, String> {
        let sides = [16, 20, 24, 32, 40, 48, 64, 128, 256];
        sides
            .into_iter()
            .map(|side| Ok((side, self.png(side)?)))
            .collect()
    }

    /// The icon file of macOS. The second of two names for one size is that of
    /// half the size on a screen with twice the points.
    pub fn icns(&self) -> Result<Vec<u8>, String> {
        let mut body = vec![];
        for (name, side) in [
            (b"ic11", 32),
            (b"ic12", 64),
            (b"ic07", 128),
            (b"ic13", 256),
            (b"ic08", 256),
            (b"ic14", 512),
            (b"ic09", 512),
            (b"ic10", 1024),
        ] {
            if side > self.0.width().max(512) {
                continue;
            }
            let data = self.png(side)?;
            body.extend_from_slice(name);
            body.extend_from_slice(&(data.len() as u32 + 8).to_be_bytes());
            body.extend_from_slice(&data);
        }
        let mut file = b"icns".to_vec();
        file.extend_from_slice(&(body.len() as u32 + 8).to_be_bytes());
        file.extend_from_slice(&body);
        Ok(file)
    }
}

#[cfg(test)]
pub fn sample(side: u32) -> Vec<u8> {
    let mut bytes = Cursor::new(vec![]);
    DynamicImage::new_rgba8(side, side)
        .write_to(&mut bytes, ImageFormat::Png)
        .unwrap();
    bytes.into_inner()
}

#[test]
fn a_small_or_other_picture_is_no_icon() {
    assert!(read(&sample(256)).is_some());
    assert!(read(&sample(255)).is_none());
    assert!(read(b"GIF89a").is_none());
    let icns = read(&sample(300)).unwrap().icns().unwrap();
    assert_eq!(&icns[..4], b"icns");
    assert_eq!(
        u32::from_be_bytes(icns[4..8].try_into().unwrap()) as usize,
        icns.len()
    );
}
