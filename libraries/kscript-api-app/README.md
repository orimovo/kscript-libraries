# kscript/api-app

An HTTP API with stored records. A bundle only lists packages. It needs a KScript after 0.18.0-rc.1.

```sh
kscript lib add kscript/api-app
```

| Adds |
| --- |
| `kscript/routes` |
| `kscript/http` |
| `kscript/orm` |
| `kscript/database` |
| `kscript/migration` |
| `kscript/policy` |

It grants no rights. Add a right to the package that needs it by name; the reply lists them in `needs`. How bundles work: [packages](https://github.com/orimovo/kscript-lang/blob/main/docs/packages.md#bundles).
