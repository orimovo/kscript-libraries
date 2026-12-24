// kscript/component client. Optional: every button and form here is a real POST
// that works without it. It sends that same form with `fetch` and puts the
// answer in place. It never builds markup, guesses a result or sends twice.
//
// After a change, run `python3 -B tools/live_client.py`.
const REGION = "[data-live]";
const TIMEOUT = 30000;
const MOST = 32;

// An input called `attributes` or `id` hides that property of its form. Read
// each one through the prototype.
const getter = (type, name) => {
    const read = Object.getOwnPropertyDescriptor(type.prototype, name).get;
    return node => read.call(node);
};
const method = (type, name) => {
    const run = type.prototype[name];
    return (node, ...args) => run.apply(node, args);
};
const childNodes = getter(Node, "childNodes");
const nodeName = getter(Node, "nodeName");
const nodeType = getter(Node, "nodeType");
const nextSibling = getter(Node, "nextSibling");
const attributes = getter(Element, "attributes");
const attribute = method(Element, "getAttribute");
const setAttribute = method(Element, "setAttribute");
const removeAttribute = method(Element, "removeAttribute");
const closest = method(Element, "closest");
const select = method(Element, "querySelectorAll");
const insertBefore = method(Node, "insertBefore");
const removeChild = method(Node, "removeChild");

const regions = () => [...document.querySelectorAll(REGION)];
const region = id => regions().find(node => attribute(node, "data-live") === id);
const own = (node, id) => attribute(closest(node, REGION) ?? node, "data-live") === id;
const base = id => document.getElementById(`live-${id}-f`);
const seal = id => base(id)?.querySelector("input[name=_seal]")?.value ?? "";
const words = control => (attribute(control, "data-bind") ?? "").split(" ");
const bare = control => (attribute(control, "name") ?? "").replace("_set.", "");

// ---- Controls ---------------------------------------------------------------

const checkable = control => control.type === "checkbox" || control.type === "radio";
const controls = scope => [...select(scope, "input,textarea,select")].filter(control => control.type !== "hidden");

function valueOf(control) {
    if (control.localName === "select") return JSON.stringify([...control.options].filter(o => o.selected).map(o => o.value));
    return checkable(control) ? String(control.checked) : control.value;
}

function defaultOf(control) {
    if (control.localName === "select") {
        const chosen = [...control.options].filter(o => o.defaultSelected);
        const shown = chosen.length || control.multiple || control.size > 1 ? chosen : [...control.options].slice(0, 1);
        return JSON.stringify((control.multiple ? shown : shown.slice(-1)).map(o => o.value));
    }
    if (control.type === "file") return "";
    return checkable(control) ? String(control.defaultChecked) : control.defaultValue;
}

function setValue(control, value) {
    if (valueOf(control) === value) return;
    if (control.localName === "select") {
        const chosen = JSON.parse(value);
        for (const option of control.options) option.selected = chosen.includes(option.value);
    } else if (checkable(control)) control.checked = value === "true";
    // A page cannot choose a file, only take the choice back.
    else if (control.type !== "file" || value === "") control.value = value;
}

// ---- Putting an answer in place ---------------------------------------------

const ownKey = node => attribute(node, "id") || attribute(node, "data-key");

// What makes an element the same one after an update: its own key, else the
// call of a form or button, or the name of a control.
function label(node) {
    const name = nodeName(node);
    if (nodeType(node) !== 1) return name;
    const key = ownKey(node);
    if (key) return `${name} #${key}`;
    const value = attribute(node, "value") ?? "";
    if (name === "FORM") return `${name} ${attribute(node, "data-live-form") ?? attribute(node, "action")}`;
    if (name === "OPTION") return `${name} ${value}`;
    if (name === "INPUT") return `${name} ${node.type} ${node.name} ${checkable(node) ? value : ""}`;
    if (name === "BUTTON") return `${name} ${node.name} ${value}`;
    return name === "TEXTAREA" || name === "SELECT" ? `${name} ${node.name}` : name;
}

const holds = "input:not([type=hidden]),textarea,select,button[value],form";

// The labels of two lists of siblings. Where some share one and hold inputs or
// buttons, what they hold tells them apart, so that no draft or focus moves to
// another record. If that cannot, they are replaced.
function identify(...lists) {
    const names = new Map(lists.flat().map(node => [node, label(node)]));
    const settle = change => {
        const twice = new Set();
        for (const list of lists) {
            const seen = new Set();
            for (const node of list) (seen.has(names.get(node)) ? twice : seen).add(names.get(node));
        }
        for (const [node, name] of names) {
            if (twice.has(name) && nodeType(node) === 1 && !ownKey(node) && (checkable(node) || select(node, holds).length)) names.set(node, change(node));
        }
    };
    settle(node => `${label(node)} ${[...select(node, holds)].map(label)}`);
    settle(() => null);
    return names;
}

function morph(from, to) {
    if (nodeType(from) !== 1) {
        if (from.nodeValue !== to.nodeValue) from.nodeValue = to.nodeValue;
        return;
    }
    // A person opened it, so an update never closes it.
    const held = name => name === "open" && ["DETAILS", "DIALOG"].includes(nodeName(from));
    for (const { name } of [...attributes(from)]) if (attribute(to, name) === null && !held(name)) removeAttribute(from, name);
    for (const { name, value } of attributes(to)) if (attribute(from, name) !== value) setAttribute(from, name, value);
    const old = [...childNodes(from)];
    const fresh = [...childNodes(to)];
    const names = identify(old, fresh);
    const waiting = new Map();
    for (const node of old) waiting.set(names.get(node), [...(waiting.get(names.get(node)) ?? []), node]);
    const plan = fresh.map(node => [node, names.get(node) === null ? undefined : waiting.get(names.get(node))?.shift()]);
    for (const rest of waiting.values()) for (const node of rest) removeChild(from, node);
    let at = childNodes(from)[0] ?? null;
    for (const [node, kept] of plan) {
        if (kept) morph(kept, node);
        const placed = kept ?? node;
        if (placed === at) at = nextSibling(at);
        else insertBefore(from, placed, at);
    }
}

function selectionOf(control) {
    try {
        return typeof control.selectionStart === "number" ? [control.selectionStart, control.selectionEnd, control.selectionDirection] : null;
    } catch { return null; }
}

// The server's markup in place. The focus, the selection and what a person typed
// since stay. `sent` holds the values that the server took.
function update(node, next, sent) {
    const active = node.contains(document.activeElement) ? document.activeElement : null;
    const range = active && selectionOf(active);
    const drafts = new Map();
    for (const control of controls(node)) {
        const value = valueOf(control);
        if (value !== defaultOf(control) && sent.get(control) !== value) drafts.set(control, value);
    }
    for (const part of select(next, "script,style")) part.remove();
    morph(node, document.importNode(next, true));
    for (const control of controls(node)) setValue(control, drafts.get(control) ?? defaultOf(control));
    if (!active) return;
    if (node.contains(active)) {
        if (document.activeElement !== active) active.focus({ preventScroll: true });
        const now = range && selectionOf(active);
        if (now && String(now) !== String(range)) active.setSelectionRange(...range);
    }
    // It is gone, or can no longer take the focus.
    if (document.activeElement !== active) {
        setAttribute(node, "tabindex", "-1");
        node.focus({ preventScroll: true });
    }
}

// `data-show="busy"`, `"failed"` and `"changed"`, in the form that was sent or
// else in the component around it.
function show(node, id, call, state) {
    for (const part of select(node, "[data-show]")) {
        if (!own(part, id)) continue;
        const form = closest(part, "[data-live-form]");
        const mine = !form || attribute(form, "data-live-form") === call;
        part.toggleAttribute("hidden", !(mine && attribute(part, "data-show") === state));
    }
}

// ---- Sending ----------------------------------------------------------------

let composing = false;
let pressing = false;
let settled = () => {};
const quiet = () => { if (!composing && !pressing) settled(); };

// An update waits until a word is written and a button is let go: the click
// would otherwise land on something else.
const idle = () => composing || pressing ? new Promise(done => { settled = done; }) : null;

const waiting = [];
const timers = new Map();
let running = null;

function entries(form, button) {
    const list = [...new FormData(form)].filter(([name]) => !name.startsWith("_seal") && name !== "_call");
    return button ? [...list, ["_call", attribute(button, "value") ?? ""]] : list;
}

// Every changed component goes along, so that all of them are drawn as they are.
function bodyOf(press) {
    const files = press.files;
    const body = files ? new FormData() : new URLSearchParams();
    for (const [name, value] of press.fields) {
        if (files) body.append(name, value);
        else if (typeof value === "string") body.append(name, value.replace(/\r\n?|\n/g, "\r\n"));
    }
    for (const node of regions()) {
        const id = attribute(node, "data-live");
        body.append(id === press.id ? "_seal" : `_seal.${id}`, seal(id));
    }
    return body;
}

// A request of the browser's own kind that also tells how much has left.
function ask(url, body, progress) {
    return new Promise((done, failed) => {
        const request = new XMLHttpRequest();
        request.open("POST", url);
        request.setRequestHeader("Accept", "text/html");
        request.setRequestHeader("X-KScript-Component", "1");
        if (progress) request.upload.onprogress = event => event.lengthComputable && progress(event.loaded / event.total * 100);
        else request.timeout = TIMEOUT;
        request.onload = () => done(request);
        request.onerror = request.ontimeout = request.onabort = failed;
        request.send(body);
    });
}

function addressOf(id) {
    const url = new URL(location.href);
    url.searchParams.set("_live", id);
    return url.pathname + url.search;
}

const remember = () => history.replaceState({ ...history.state, live: regions().map(node => [attribute(node, "data-live"), seal(attribute(node, "data-live"))]) }, "");

// `bind.address`: the page's address says what is shown.
function writeAddress() {
    const url = new URL(location.href);
    for (const control of document.querySelectorAll("[data-bind~=address]")) {
        if (checkable(control) && !control.checked && control.type === "radio") continue;
        const value = checkable(control) ? (control.checked ? control.value : "") : control.value;
        if (value) url.searchParams.set(bare(control), value);
        else url.searchParams.delete(bare(control));
    }
    if (url.href !== location.href) history.replaceState(history.state, "", url);
}

async function send(press) {
    const { id, call } = press;
    const node = region(id);
    // The button or form is gone, so nobody can mean it any more.
    if (id && (!node || (call && ![...select(node, "[name=_call]")].some(part => part.value === call && !part.disabled)))) return;
    const bars = node ? [...select(node, "[data-progress]")] : [];
    if (node) {
        setAttribute(node, "aria-busy", "true");
        show(node, id, call, "busy");
    }
    let answer = null;
    try {
        answer = await ask(addressOf(id), bodyOf(press), press.files && (part => { for (const bar of bars) bar.value = part; }));
    } catch { /* The page cannot know whether it arrived, so it says so and sends nothing again. */ }
    await idle();
    if (answer && !answer.responseURL.includes("_live=")) return location.assign(answer.responseURL);
    const html = answer?.getResponseHeader("content-type")?.startsWith("text/html");
    const parts = html ? [...new DOMParser().parseFromString(answer.responseText, "text/html").querySelectorAll(REGION)] : [];
    const { status } = answer ?? {};
    if (status === 413 && node) {
        // Nobody read what came with it, so the answer knows only what is wrong.
        for (const next of parts.flatMap(part => [...select(part, "[aria-invalid]")])) {
            const id = attribute(next, "aria-describedby");
            const shown = document.getElementById(id);
            const control = controls(node).find(part => part.form === shown?.closest("form") && part.name === next.name);
            if (!control) continue;
            shown.textContent = next.ownerDocument.getElementById(id).textContent;
            for (const name of ["aria-invalid", "aria-describedby"]) setAttribute(control, name, attribute(next, name));
        }
        parts.length = 0;
    }
    const taken = status === 200 && !press.check ? press.sent : new Map();
    for (const next of parts) {
        const now = region(attribute(next, "data-live"));
        if (now && !next.parentElement.closest(REGION)) update(now, next, taken);
    }
    if (!node?.isConnected) return;
    removeAttribute(node, "aria-busy");
    show(node, id, call, parts.length ? ([403, 409].includes(status) ? "changed" : "") : status === 413 ? "" : "failed");
    for (const bar of bars) removeAttribute(bar, "value");
    if (status === 200) writeAddress();
    if (parts.length) remember();
    if ([413, 422].includes(status) && node.contains(document.activeElement)) {
        [...select(node, "[aria-invalid=true]")].find(control => own(control, id))?.focus();
    }
    node.dispatchEvent(new CustomEvent("live:drawn", { bubbles: true, detail: { id, call, status } }));
}

async function push(press) {
    if (press.key) {
        const same = waiting.findIndex(other => other.key === press.key);
        if (same >= 0) waiting.splice(same, 1);
    }
    if (waiting.length >= MOST) return show(region(press.id), press.id, press.call, "failed");
    waiting.push(press);
    if (running) return;
    while ((running = waiting.shift())) {
        try { await send(running); } catch (error) { reportError(error); }
    }
}

const later = (key, wait, run) => {
    clearTimeout(timers.get(key));
    timers.set(key, setTimeout(run, wait));
};

// What a control outside a form sends, or the check of one inside a form.
function changed(control) {
    const node = closest(control, REGION);
    const form = control.form;
    if (!node || !form || !control.isConnected) return;
    const id = attribute(node, "data-live");
    const call = attribute(form, "data-live-form") ?? "";
    const name = bare(control);
    const fields = entries(form).filter(([, value]) => typeof value === "string");
    const sent = new Map(controls(node).map(part => [part, valueOf(part)]));
    push({ id, call, fields: [...fields, ["_call", call], ...(call ? [["_check", name]] : [])], sent, check: call !== "", key: `${id} ${call} ${name}` });
}

const typing = event => {
    const control = event.target;
    if (!control.matches?.("[data-bind]")) return;
    const list = words(control);
    const node = closest(control, REGION);
    if (!node) return;
    const key = `${attribute(node, "data-live")} ${bare(control)}`;
    if (event.type === "input" && list.includes("live") && !event.isComposing) {
        const wait = list.map(word => /^(\d+)(ms|s)$/.exec(word)).find(Boolean);
        const at = control.localName === "select" || checkable(control) ? 0 : 250;
        later(key, wait ? wait[1] * (wait[2] === "s" ? 1000 : 1) : at, () => changed(control));
    }
    const left = event.type === "focusout" && list.includes("blur") && (valueOf(control) !== defaultOf(control) || attribute(control, "aria-invalid"));
    if (left || (event.type === "change" && list.includes("change"))) later(key, 0, () => changed(control));
};

for (const type of ["input", "change", "focusout"]) document.addEventListener(type, typing);

document.addEventListener("submit", event => {
    const form = event.target;
    const node = closest(form, REGION);
    const own = node && (attribute(form, "data-live-form") ?? (attribute(form, "id") === `live-${attribute(node, "data-live")}-f` ? "" : null));
    if (event.defaultPrevented || !node || own === null) return;
    event.preventDefault();
    const id = attribute(node, "data-live");
    const call = own || (event.submitter ? attribute(event.submitter, "value") : "") || "";
    const key = own ? `${id} form ${call}` : null;
    // A double click sends a form once. Every press of a button counts.
    if (key && [running, ...waiting].some(press => press?.key === key)) return;
    for (const [name, timer] of timers) if (name.startsWith(`${id} `)) clearTimeout(timer);
    const fields = [...entries(form), ["_call", call], ...(own ? entries(base(id)) : [])];
    const sent = new Map(controls(node).filter(part => part.form === form || part.form === base(id)).map(part => [part, valueOf(part)]));
    push({ id, call, fields, sent, key, files: attribute(form, "enctype") === "multipart/form-data" });
});

document.addEventListener("compositionstart", () => { composing = true; });
document.addEventListener("compositionend", event => { composing = false; quiet(); typing({ type: "input", target: event.target }); });
document.addEventListener("pointerdown", () => { pressing = true; }, true);
// The click comes right after the button is let go.
for (const type of ["pointerup", "pointercancel"]) document.addEventListener(type, () => setTimeout(() => { pressing = false; quiet(); }), true);

// `data-drop`: files dropped there go to its file input.
const dropped = event => {
    const zone = event.target.closest?.("[data-drop]");
    const input = zone?.querySelector("input[type=file]");
    if (!input || !event.dataTransfer?.types.includes("Files")) return;
    event.preventDefault();
    zone.toggleAttribute("data-over", event.type === "dragover");
    if (event.type !== "drop") return;
    const files = new DataTransfer();
    for (const file of [...event.dataTransfer.files].slice(0, input.multiple ? undefined : 1)) files.items.add(file);
    input.files = files.files;
    for (const type of ["input", "change"]) input.dispatchEvent(new Event(type, { bubbles: true }));
};
for (const type of ["dragover", "dragleave", "drop"]) document.addEventListener(type, dropped);

// The browser went back to this page and drew it as it first was.
if (performance.getEntriesByType("navigation")[0]?.type === "back_forward" && history.state?.live) {
    for (const [id, text] of history.state.live) {
        const field = base(id)?.querySelector("input[name=_seal]");
        if (field) field.value = text;
    }
    push({ id: "", call: "", fields: [["_call", ""]], sent: new Map() });
} else remember();
