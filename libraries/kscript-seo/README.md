# kscript/seo

The head tags of a page as one typed value. It returns [`view.Html`](../kscript-view/README.md) and every value goes through a checked view slot.

````kscript
import "kscript/seo" as seo

echo seo.head(seo.Page(
    title: "Tea & Toast",
    description: "A short book",
    url: "https://example.org/fr/tea/",
    image: "https://example.org/cover.png",
    locale: "fr_FR",
    alternates: [
        seo.Alternate(lang: "en", url: "https://example.org/tea/", locale: "en_GB"),
        seo.Alternate(lang: "fr", url: "https://example.org/fr/tea/", locale: "fr_FR")
    ],
    xDefault: "https://example.org/tea/"
))
````

In a view, write `{seo.head(page)}` inside `<head>`.

| `Page` field | Tags | When left out |
|---|---|---|
| `title` (required) | `og:title` | |
| `description` | `og:description` | No tag |
| `url` | `canonical`, `og:url` | No tags |
| `image` | `og:image` | No tag |
| `locale` | `og:locale` | No tag |
| `alternates` | An `hreflang` link each, and `og:locale:alternate` for each other `locale` | No tags |
| `xDefault` | `hreflang="x-default"` | No tag |
| `type` | `og:type` | `website` |
| `card` | `twitter:card` | `summary_large_image` |

| Rule | Detail |
|---|---|
| URLs | Relative, `http` or `https`. Anything else, such as `javascript:` or `//host`, throws |
| Social images and addresses | Pass absolute URLs: sites that read Open Graph tags need them |
| Not written | `<title>` and `<meta name="description">`. Write them in your view |
| Compiler | Needs one newer than 0.13.0, with `meta`, `link` and `hreflang` view slots |

Check the package with `python3 -B tests/seo_head.py "$(command -v kscript)"`.
