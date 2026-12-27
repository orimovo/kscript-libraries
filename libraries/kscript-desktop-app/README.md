# kscript/desktop-app

A desktop application with windows. A bundle only lists packages. It needs a KScript after 0.18.0-rc.1.

```sh
kscript lib add kscript/desktop-app
```

| Adds |
| --- |
| `kscript/desktop` |
| `kscript/component` |
| `kscript/view` |

It grants no rights. Add a right to the package that needs it by name; the reply lists them in `needs`. How bundles work: [packages](https://github.com/orimovo/kscript-lang/blob/main/docs/packages.md#bundles).
