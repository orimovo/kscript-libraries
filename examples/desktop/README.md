# Windows to try

| File | What it shows |
| --- | --- |
| [counter.kscript](counter.kscript) | A button, and a menu item with a key |
| [recipes.kscript](recipes.kscript) | One [component](components/recipe-card.kscript) twice. It has a look for a page and one for a window |
| [life.kscript](life.kscript) | Conway's Game of Life: 960 cells to click, a clock, choices, a slider and menus. The [rules](lib/life.kscript) know nothing of the window |

From the root of the repository, put the packages beside the samples and run one.

```sh
app=$(mktemp -d)
cp -R examples/desktop/. libraries/kscript-{component,desktop,html,http,query,router,view,web} "$app/"
cd "$app"
kscript lock life.kscript
kscript life.kscript
```

`kscript build --app` makes Life Lab something to open with a double click, in `dist`. Its name is under `app` in [kscript.json](kscript.json).

`python3 -B tests/desktop_samples.py "$(command -v kscript)"` plays all three without a screen.
