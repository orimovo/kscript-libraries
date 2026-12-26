# kscript/color

Read, change and write colours, and test their contrast. No right is needed.

```kscript
import "kscript/color" as color

let brand = color.read("rebeccapurple") ?? color.rgb(0, 0, 0)
echo brand.hex                                    // #663399
echo brand->lighten(0.4).hex                      // #a385c2
echo brand->darken(0.2).hex                       // #52297a
echo brand->fade(0.5)->css()                      // rgb(102 51 153 / 0.5)
echo brand->contrast(brand->ink()) >= 4.5         // true
```

| Call | Gives |
| --- | --- |
| `read(text)` | `Color?` from `#rgb`, `#rrggbb` (with alpha too), `rgb()`, `rgba()` or a colour name of CSS |
| `rgb(r, g, b, alpha:)` | A `Color` from parts |
| `.hex`, `->css()` | `#rrggbb`, and for a colour that is not solid `rgb(r g b / alpha)` |
| `->lighten(share)`, `->darken(share)` | With that share of white or black, 0.0 to 1.0 |
| `->mix(other, share:)` | Between two colours, half and half without `share` |
| `->contrast(other)`, `->luminance()` | The ratio of WCAG, 1.0 to 21.0. Normal text needs 4.5 |
| `->ink()` | Black or white, whichever reads better on it |

`hsl()` and `oklch()` are not read.
