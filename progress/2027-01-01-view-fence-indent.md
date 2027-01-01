# Closing fences of views at column 0

2027-01-01. A coming compiler takes the closing fence's indentation off every line of a fenced
block, and refuses a line indented less than the fence. Fourteen `view` blocks kept their markup
left of an indented closing fence: seven in `kscript-component`, six in `examples/issues-web` and
one in `examples/desktop`. Their closing fences are now at column 0.

Nothing else changes. Today's compiler does not read the indentation of a closing fence, so each
view holds the same text. `kscript-component` is 0.1.0-rc.20.
