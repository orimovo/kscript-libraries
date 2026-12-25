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

    /// Those that Windows picks from, each with its side. It reads a PNG picture
    /// for certain only at 256 pixels, so the smaller ones are bitmaps.
    pub fn sizes(&self) -> Result<Vec<(u32, Vec<u8>)>, String> {
        let mut all: Vec<_> = [16, 20, 24, 32, 40, 48, 64]
            .into_iter()
            .map(|side| (side, self.bitmap(side)))
            .collect();
        all.push((256, self.png(256)?));
        Ok(all)
    }

    /// A bitmap as an icon holds it: its head names twice the height, the rows
    /// go from the bottom up, and a mask of one bit a pixel follows the colours.
    fn bitmap(&self, side: u32) -> Vec<u8> {
        let image = self
            .0
            .resize_exact(side, side, FilterType::Lanczos3)
            .to_rgba8();
        let mut out = [40, side, side * 2, 1 | 32 << 16, 0, 0, 0, 0, 0, 0]
            .map(u32::to_le_bytes)
            .concat();
        let mut mask = vec![];
        for y in (0..side).rev() {
            let mut row = vec![0u8; side.div_ceil(32) as usize * 4];
            for x in 0..side {
                let [r, g, b, a] = image.get_pixel(x, y).0;
                out.extend([b, g, r, a]);
                if a == 0 {
                    row[x as usize / 8] |= 0x80 >> (x % 8);
                }
            }
            mask.extend(row);
        }
        out.extend(mask);
        out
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

#[test]
fn windows_gets_bitmaps_and_one_png() {
    // Red above blue, and the first column is not there.
    let mut image = image::RgbaImage::from_pixel(256, 256, image::Rgba([255, 0, 0, 255]));
    for (x, y, pixel) in image.enumerate_pixels_mut() {
        if y >= 128 {
            *pixel = image::Rgba([0, 0, 255, 255]);
        }
        if x < 64 {
            *pixel = image::Rgba([0, 0, 0, 0]);
        }
    }
    let sizes = Icon(DynamicImage::ImageRgba8(image)).sizes().unwrap();
    let (last, small) = sizes.split_last().unwrap();
    assert_eq!(last.0, 256);
    assert!(last.1.starts_with(b"\x89PNG"));
    for (side, data) in small {
        let (side, row) = (*side as usize, side.div_ceil(32) as usize * 4);
        assert_eq!(data[..4], 40u32.to_le_bytes());
        assert_eq!(data[8..12], (side as u32 * 2).to_le_bytes());
        assert_eq!(data.len(), 40 + side * side * 4 + side * row);
        // The bottom row comes first, blue before green and red.
        let at = |x: usize, y: usize| &data[40 + (y * side + x) * 4..][..4];
        assert_eq!(at(side - 2, 0), [255, 0, 0, 255]);
        assert_eq!(at(side - 2, side - 1), [0, 0, 255, 255]);
        assert_eq!(at(0, 0)[3], 0);
        let mask = &data[40 + side * side * 4..];
        let gone = |x: usize| mask[x / 8] & (0x80 >> (x % 8)) != 0;
        assert_eq!((gone(0), gone(side - 1)), (true, false));
    }
}
