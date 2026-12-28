// kscript/component client. Optional: every button and form here is a real POST
// that works without it. It sends that same form with `fetch` and puts the
// answer in place. It never builds markup, guesses a result or sends twice.
//
// After a change, run `python3 -B tools/live_client.py`.
const REGION = "[data-live]";
const WAIT = 30000;
const STILL = { preventScroll: true };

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
const put = method(Element, "setAttribute");
const removeAttribute = method(Element, "removeAttribute");
const closest = method(Element, "closest");
const pick = method(Element, "querySelectorAll");
const select = (node, what) => [...pick(node, what)];
const insertBefore = method(Node, "insertBefore");
const removeChild = method(Node, "removeChild");

const all = selector => [...document.querySelectorAll(selector)];
const listening = () => all("[data-on]");
const idOf = node => attribute(node, "data-live");
const regions = () => all(REGION);
const listen = (types, run, capture) => types.split(" ").forEach(type => document.addEventListener(type, run, capture));
const region = id => regions().find(node => idOf(node) === id);
const own = (node, id) => idOf(closest(node, REGION) ?? node) === id;
const base = id => document.getElementById(`live-${id}-f`);
const seal = id => base(id)?.querySelector("input[name=_seal]")?.value ?? "";
const words = control => (attribute(control, "data-bind") ?? "").split(" ");
const bare = control => (attribute(control, "name") ?? "").replace("_set.", "");

// ---- Controls ---------------------------------------------------------------

const checkable = control => control.type === "checkbox" || control.type === "radio";
const controls = scope => select(scope, "input,textarea,select").filter(control => control.type !== "hidden");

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

const ownKey = node => attribute(node, "id") || attribute(node, "data-key") || attribute(node, "data-item");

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
    settle(node => `${label(node)} ${select(node, holds).map(label)}`);
    settle(() => null);
    return names;
}

function morph(from, to) {
    if (nodeType(from) !== 1) {
        if (from.nodeValue !== to.nodeValue) from.nodeValue = to.nodeValue;
        return;
    }
    // A player or a map goes on: the author says that nothing in here changes.
    if (attribute(from, "data-keep") !== null && attribute(to, "data-keep") !== null) return;
    // What has streamed in stays while the address is the same.
    if (attribute(from, "data-stream") !== null && attribute(from, "data-stream") === attribute(to, "data-stream")) return;
    // A person opened it, so an update never closes it.
    const held = name => name === "open" && ["DETAILS", "DIALOG"].includes(nodeName(from));
    // A field that grew stays as tall until it is measured again.
    const tall = nodeName(from) === "TEXTAREA" && attribute(from, "data-grow") !== null && from.style.height;
    for (const { name } of [...attributes(from)]) if (attribute(to, name) === null && !held(name)) removeAttribute(from, name);
    for (const { name, value } of attributes(to)) if (attribute(from, name) !== value) put(from, name, value);
    if (tall) from.style.height = tall;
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
    const seen = new Set(select(node, "[autofocus]"));
    for (const part of select(next, "script,style")) part.remove();
    drawing = true;
    morph(node, document.importNode(next, true));
    drawing = false;
    for (const control of controls(node)) {
        const [mine, shown] = [drafts.get(control), defaultOf(control)];
        // Only blank space differs where somebody types: the next word follows.
        if (control === active && range && mine === undefined && valueOf(control) !== shown && valueOf(control).trim() === shown.trim()) control.defaultValue = control.value;
        else setValue(control, mine ?? shown);
    }
    const wants = select(node, "[autofocus]").find(part => !seen.has(part));
    if (wants) return wants.focus();
    if (!active) return;
    // What was dragged by its keys can stand in another list now.
    const moved = !node.contains(active) && attribute(active, "data-item") !== null
        && select(node, "[data-item]").find(part => ["data-item", "data-drag"].every(name => attribute(part, name) === attribute(active, name)));
    if (moved) return focusAgain(moved);
    if (node.contains(active)) {
        if (document.activeElement !== active) focusAgain(active);
        const now = range && selectionOf(active);
        if (now && String(now) !== String(range)) active.setSelectionRange(...range);
    }
    // It is gone, or can no longer take the focus.
    if (document.activeElement !== active) {
        put(node, "tabindex", "-1");
        focusAgain(node);
    }
}

// The focus was there before, so no `on:focus` hears of it.
function focusAgain(part) {
    drawing = true;
    part.focus(STILL);
    drawing = false;
}

// `data-show="busy"`, `"failed"` and `"changed"`, in the form that was sent or
// else in the component around it. The library's own words show only where the
// author wrote none.
function show(node, id, call, state) {
    const mine = part => {
        const form = closest(part, "[data-live-form]");
        return attribute(part, "data-show") === state && (!form || attribute(form, "data-live-form") === call);
    };
    const parts = select(node, "[data-show]").filter(part => own(part, id) && !["unsent", "offline"].includes(attribute(part, "data-show")));
    let written = parts.some(part => mine(part) && attribute(part, "data-own") === null);
    let top = node;
    while (closest(top.parentElement, REGION)) top = closest(top.parentElement, REGION);
    // The library's own words stand in the outermost component.
    for (const part of new Set([...parts, ...select(top, "[data-own]").filter(part => own(part, idOf(top)))])) {
        const shown = mine(part) && !(written && attribute(part, "data-own") !== null);
        part.toggleAttribute("hidden", !shown);
        written ||= shown;
    }
}

// `data-show="unsent"`: something here is typed and not sent. `"offline"`: the
// browser has no connection.
function signs() {
    for (const part of document.querySelectorAll("[data-show=unsent],[data-show=offline]")) {
        const scope = closest(part, "[data-live-form]") ?? closest(part, REGION);
        const on = attribute(part, "data-show") === "offline" ? !navigator.onLine
            : scope && controls(scope).some(control => valueOf(control) !== defaultOf(control));
        part.toggleAttribute("hidden", !on);
    }
}

// `<textarea data-grow>` is as tall as what is in it.
function grow(area) {
    // It is short while it is measured, which moves what is scrolled around it.
    const scrolled = [];
    for (let part = area.parentElement; part; part = part.parentElement) if (part.scrollTop) scrolled.push([part, part.scrollTop]);
    area.style.height = "";
    // One that nobody sees yet has no size to take.
    if (area.scrollHeight) area.style.height = `${area.scrollHeight + area.offsetHeight - area.clientHeight}px`;
    for (const [part, top] of scrolled) if (part.scrollTop !== top) part.scrollTo({ top, behavior: "instant" });
}
listen("input focusin", event => event.target.matches?.("textarea[data-grow]") && grow(event.target));

// ---- Sending ----------------------------------------------------------------

let composing = false;
let drawing = false;
let pressing = false;
let settled = () => {};
const quiet = () => { if (!composing && !pressing) settled(); };

// An update waits until a word is written and a button is let go: the click
// would otherwise land on something else.
const idle = () => composing || pressing ? new Promise(done => { settled = done; }) : null;

const waiting = [];
const timers = new Map();
let running = null;
// The page that is shown, its number and its address. After the back button
// the browser has another address until that page has come.
let page = 0;
let here = "";
const address = () => location.pathname + location.search;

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
    // The components around it first, and only what differs from the page as
    // the server draws it. The payload `e30` is an empty one.
    const node = region(press.id);
    const rank = part => part === node ? 0 : part.contains(node) ? 1 : 2;
    const parts = regions().filter(part => part === node || !seal(idOf(part)).includes(".e30."));
    for (const part of parts.sort((a, b) => rank(a) - rank(b)).slice(0, 256)) {
        const id = idOf(part);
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
        else request.timeout = WAIT;
        request.onload = () => done(request);
        request.onerror = request.ontimeout = request.onabort = failed;
        request.send(body);
    });
}

function addressOf(id) {
    const url = new URL(here, location.href);
    url.searchParams.set("_live", id);
    return url.pathname + url.search;
}

const remember = () => here === address() && history.replaceState({ ...history.state, live: regions().map(node => [idOf(node), seal(idOf(node))]) }, "");

// `bind.address`: the page's address says what is shown.
function writeAddress() {
    if (here !== address()) return;
    const url = new URL(location.href);
    for (const control of document.querySelectorAll("[data-bind~=address]")) {
        if (checkable(control) && !control.checked && control.type === "radio") continue;
        const value = checkable(control) ? (control.checked ? control.value : "") : control.value;
        if (value) url.searchParams.set(bare(control), value);
        else url.searchParams.delete(bare(control));
    }
    if (url.href !== location.href) history.replaceState(history.state, "", url);
    here = address();
}

// Where an action leads, or the file that it made.
function goOn(link) {
    const data = attribute(link, "data-file");
    if (data === null) return visit(link.href);
    const file = document.createElement("a");
    file.href = URL.createObjectURL(new Blob([Uint8Array.from(atob(data), char => char.charCodeAt(0))]));
    file.download = attribute(link, "data-name");
    file.click();
    setTimeout(() => URL.revokeObjectURL(file.href), WAIT);
}

async function send(press) {
    if (press.visit) return more.open(press);
    // A button of the page before is not the same one here.
    if (press.page !== page) return;
    const { id, call } = press;
    const node = region(id);
    // The button or form is gone, so nobody can mean it any more.
    const still = press.on ? press.on.isConnected && heard(press.on).some(on => on.call === call)
        : call === "" || (node && select(node, "[name=_call]").some(part => part.value === call && !part.disabled));
    if (id && !(node && still)) return;
    const bars = node ? select(node, "[data-progress]") : [];
    if (node && !press.quiet) {
        for (const part of [node, press.button]) if (part) put(part, "aria-busy", "true");
        show(node, id, call, "busy");
    }
    // A check of one input runs no action, so no script of the site hears of it.
    if (!press.check) node?.dispatchEvent(new CustomEvent("live:send", { bubbles: true, detail: { id, call } }));
    let answer = null;
    try {
        answer = await ask(addressOf(id), bodyOf(press), press.files && (part => { for (const bar of bars) bar.value = part; }));
    } catch { /* The page cannot know whether it arrived, so it says so and sends nothing again. */ }
    await idle();
    if (answer && !answer.responseURL.includes("_live=")) return location.assign(answer.responseURL);
    const html = answer?.getResponseHeader("content-type")?.startsWith("text/html");
    const drawn = html && new DOMParser().parseFromString(answer.responseText, "text/html");
    const parts = html ? [...drawn.querySelectorAll(REGION)] : [];
    const { status } = answer ?? {};
    if (status === 413 && node) {
        // Nobody read what came with it, so the answer knows only what is wrong.
        for (const next of parts.flatMap(part => select(part, "[aria-invalid]"))) {
            const id = attribute(next, "aria-describedby");
            const shown = document.getElementById(id);
            const control = controls(node).find(part => part.form === shown?.closest("form") && part.name === next.name);
            if (!control) continue;
            shown.textContent = next.ownerDocument.getElementById(id).textContent;
            for (const name of ["aria-invalid", "aria-describedby"]) put(control, name, attribute(next, name));
        }
        parts.length = 0;
    }
    const taken = status === 200 && !press.check ? press.sent : new Map();
    for (const next of parts) {
        const now = region(idOf(next));
        if (now && !next.parentElement.closest(REGION)) update(now, next, taken);
    }
    // Without an answer nothing here is new, and nothing asks again by itself.
    if (parts.length) settle(true);
    const link = drawn && drawn.querySelector("body>[data-go]");
    if (link) goOn(link);
    // What the page shows is gone, perhaps by this very action.
    else if ([404, 410].includes(status) && !parts.length && !press.quiet && !press.auto) return location.reload();
    if (!node?.isConnected) return;
    for (const part of [node, press.button]) if (part) removeAttribute(part, "aria-busy");
    // A timer that did not get through tries again by itself.
    // 204: the action ran and asked to leave the page as it is.
    if (!press.quiet || parts.length) show(node, id, call, parts.length || link || status === 204 ? ([403, 409].includes(status) && !press.quiet ? "changed" : "") : status === 413 ? "" : "failed");
    for (const bar of bars) removeAttribute(bar, "value");
    if (status === 200) writeAddress();
    if (parts.length) remember();
    if (!press.quiet && !press.auto && [413, 422].includes(status) && node.contains(document.activeElement)) {
        select(node, "[aria-invalid=true]").find(control => own(control, id))?.focus();
    }
    if (!press.check) node.dispatchEvent(new CustomEvent("live:drawn", { bubbles: true, detail: { id, call, status } }));
}

async function push(press) {
    press.page = page;
    if (press.key) {
        const same = waiting.findIndex(other => other.key === press.key);
        if (same >= 0) waiting.splice(same, 1);
    }
    if (waiting.length > 31) return press.quiet || show(region(press.id), press.id, press.call, "failed");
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
    const id = idOf(node);
    const call = attribute(form, "data-live-form") ?? "";
    const name = bare(control);
    const fields = entries(form).filter(([, value]) => typeof value === "string");
    const sent = new Map(controls(node).map(part => [part, valueOf(part)]));
    push({ id, call, fields: [...fields, ["_call", call], ...(call ? [["_check", name]] : [])], sent, check: call !== "", key: `${id} ${call} ${name}` });
}

const span = word => {
    const [, count, unit] = /^(\d+)(ms|s)$/.exec(word) ?? [];
    return count && count * (unit === "s" ? 1000 : 1);
};

const typing = event => {
    const control = event.target;
    if (!control.matches?.("[data-bind]")) return;
    const list = words(control);
    const node = closest(control, REGION);
    if (!node) return;
    const key = `${idOf(node)} ${bare(control)}`;
    if (event.type === "input" && list.includes("live") && !event.isComposing) {
        const wait = list.map(span).find(Boolean);
        const at = control.localName === "select" || checkable(control) ? 0 : 250;
        later(key, wait ?? at, () => changed(control));
    }
    const left = event.type === "focusout" && list.includes("blur") && (valueOf(control) !== defaultOf(control) || attribute(control, "aria-invalid"));
    if (left || (event.type === "change" && list.includes("change"))) later(key, 0, () => changed(control));
};

listen("input change focusout", typing);

// Sends a form, or the component's own one, which each button outside a form uses.
function submit(node, form, call, extra) {
    const id = idOf(node);
    for (const [name, timer] of timers) if (name.startsWith(`${id} `)) clearTimeout(timer);
    const mine = form !== base(id);
    const fields = [...entries(form), ["_call", call], ...(mine ? entries(base(id)) : [])];
    const sent = new Map(controls(node).filter(part => part.form === form || part.form === base(id)).map(part => [part, valueOf(part)]));
    push({ id, call, fields, sent, key: mine ? `${id} form ${call}` : null, files: attribute(form, "enctype") === "multipart/form-data", ...extra });
}

listen("submit", event => {
    const form = event.target;
    const button = event.submitter;
    const node = closest(form, REGION);
    const own = node && (attribute(form, "data-live-form") ?? (attribute(form, "id") === `live-${idOf(node)}-f` ? "" : null));
    if (event.defaultPrevented || !node || own === null) return;
    event.preventDefault();
    const call = own || (button ? attribute(button, "value") : "") || "";
    // A double click sends a form once. Every press of a button counts.
    if (own && [running, ...waiting].some(press => press?.key === `${idOf(node)} form ${call}` && !press.auto)) return;
    if (button && !allows(button, "click", (attribute(button, "data-words") ?? "").split("."))) return;
    submit(node, form, call, { button });
});

// ---- Events -----------------------------------------------------------------

// Each line of `data-on`: the event with its words, what it takes, the call.
const heard = node => (attribute(node, "data-on") ?? "").split("\n").filter(Boolean).map(line => {
    const [event, kind, ...call] = line.split(" ");
    const [type, ...words] = event.split(".");
    return { event, type, words, kind, call: call.join(" ") };
});

// `.once` and `.limit.1s`, for each element.
let ran = new WeakMap();
function allows(node, event, words) {
    const times = ran.get(node) ?? {};
    ran.set(node, times);
    const limit = span(words[words.indexOf("limit") + 1]) ?? 0;
    const last = times[event];
    if (last !== undefined && (words.includes("once") || Date.now() - last < limit)) return false;
    times[event] = Date.now();
    return true;
}

// What happens again by itself or while typing replaces the one before it.
const repeats = ["input", "change", "focus", "blur", "every", "visible", "load"];

function fire(node, on, values = {}) {
    const { event, type, words, kind, call } = on;
    const place = closest(node, REGION);
    if (!place) return;
    const id = idOf(place);
    const key = repeats.includes(type) ? `${id} on ${event} ${call}` : null;
    const run = () => {
        if (!node.isConnected || !allows(node, event, words)) return;
        const form = base(id);
        const sent = new Map(controls(place).filter(part => part.form === form).map(part => [part, valueOf(part)]));
        const more = Object.entries(values).map(([name, value]) => [`_event.${name}`, String(value)]);
        push({ id, call, on: node, key, sent, quiet: type === "every", fields: [...entries(form), ["_call", call], ["_kind", kind], ...more] });
    };
    const wait = type !== "every" && !words.includes("limit") && (words.map(span).find(Boolean) ?? (type === "input" && 250));
    if (wait) later(key, wait, run);
    else run();
}

const others = ["page", "limit", "once", "self"];
const keyed = word => !others.includes(word) && !span(word);

function pressed(event, words) {
    const held = { ctrl: event.ctrlKey || event.metaKey, alt: event.altKey, shift: event.shiftKey };
    const key = event.key.toLowerCase().replace(" ", "space").replace("arrow", "");
    const wanted = words.filter(word => keyed(word) && !(word in held));
    if (!wanted.length && !words.some(word => word in held)) return true;
    return (!wanted.length || wanted[0] === key) && Object.keys(held).every(name => held[name] === words.includes(name));
}

// Where a point is in an element, with what is scrolled away.
function within(node, x, y) {
    const box = node.getBoundingClientRect();
    return { x: Math.round(x - box.left + node.scrollLeft), y: Math.round(y - box.top + node.scrollTop) };
}

function hear(event) {
    const { target } = event;
    const type = { pointerdown: "press", pointerup: "release", focusin: "focus", focusout: "blur" }[event.type] ?? event.type;
    if (drawing || event.isComposing || nodeType(target) !== 1) return;
    const nodes = [];
    for (let node = closest(target, "[data-on]"); node; node = node.parentElement && closest(node.parentElement, "[data-on]")) nodes.push(node);
    // What has the focus takes the key first: a field what somebody types, a
    // button or link what presses it.
    const taken = !(event.ctrlKey || event.metaKey || event.altKey || event.key === "Escape")
        && target.matches("input,textarea,select,[contenteditable]" + (["Enter", " "].includes(event.key) ? ",a,button,summary" : ""));
    if (type === "keydown") for (const node of all('[data-on*=".page"]')) if (!nodes.includes(node)) nodes.push(node);
    for (const node of nodes) for (const on of heard(node)) {
        const { words } = on;
        if (on.type !== type || (words.includes("self") && node !== target)) continue;
        if (["focus", "blur"].includes(type) && node.contains(event.relatedTarget)) continue;
        if (["close", "cancel"].includes(type) && node !== target) continue;
        const values = {};
        if (type === "keydown") {
            const whole = words.includes("page");
            if (!(whole || node.contains(target)) || !pressed(event, words)) continue;
            if (taken && node !== target && (whole || words.some(keyed))) continue;
            values.key = event.key;
            if (words.some(word => keyed(word) && word !== "tab")) event.preventDefault();
            // One that is held down runs as often as it is answered.
            if (event.repeat && running) continue;
        }
        if (["press", "release"].includes(type)) {
            Object.assign(values, within(node, event.clientX, event.clientY));
        }
        if (["input", "change"].includes(type)) values.value = checkable(target) && !target.checked ? "" : target.value;
        fire(node, on, values);
    }
}
listen("keydown dblclick focusin focusout input change pointerdown pointerup", hear);
listen("close cancel", hear, true);

// `on:input.1s=\{save\}` beside `on:submit`: the form sends itself.
const saves = event => {
    const form = event.target.form;
    const node = form && closest(form, REGION);
    const [type, ...words] = (node && attribute(form, "data-save") || "").split(".");
    if (type !== event.type) return;
    const call = attribute(form, "data-live-form");
    later(`${idOf(node)} save ${call}`, words.map(span).find(Boolean) ?? (type === "input" ? 1000 : 0), () => form.isConnected && submit(node, form, call, { auto: true }));
};
for (const type of ["input", "change"]) {
    document.addEventListener(type, saves);
    document.addEventListener(type, signs);
}
for (const type of ["online", "offline"]) addEventListener(type, signs);

const clocks = new Map();
let started = new WeakSet();
const watcher = new IntersectionObserver(entries => {
    for (const { target, isIntersecting } of entries) if (isIntersecting) for (const on of heard(target)) if (on.type === "visible") fire(target, on);
});

const placeOf = node => {
    let top = 0;
    for (let part = node; part; part = part.offsetParent) top += part.offsetTop || 0;
    return top;
};

// `data-stream="/answer/7"`: what a socket of this site sends is added as text.
const streamed = new WeakSet();
function stream(node) {
    const url = new URL(attribute(node, "data-stream"), location.href);
    if (streamed.has(node) || url.host !== location.host) return;
    streamed.add(node);
    url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
    const socket = new WebSocket(url);
    socket.onmessage = event => node.isConnected ? node.append(event.data) : socket.close();
}

// After each drawing: starts what runs by itself, and stops what is gone.
function settle(drawn) {
    signs();
    all("textarea[data-grow]").forEach(grow);
    all("[data-stream]").forEach(stream);
    widen();
    const now = new Set();
    for (const node of listening()) for (const on of heard(node)) {
        if (on.type === "load" && !started.has(node)) started.add(node) && fire(node, on);
        if (on.type === "visible") {
            // One that more has moved down asks again if it is still in view.
            const place = placeOf(node);
            if (drawn && node.live === place) continue;
            node.live = place;
            watcher.unobserve(node);
            watcher.observe(node);
        }
        if (on.type === "every") {
            const id = idOf(closest(node, REGION));
            const key = `${id} ${on.event} ${on.call}`;
            now.add(key);
            if (clocks.has(key)) continue;
            clocks.set(key, setInterval(() => {
                const at = listening().find(part => own(part, id) && heard(part).some(other => other.event === on.event && other.call === on.call));
                // Nothing queues behind itself, and a page that nobody sees rests.
                if (at && !document.hidden && navigator.onLine && ![running, ...waiting].some(press => press?.quiet && press.call === on.call && press.on === at)) fire(at, on);
            }, span(on.words[0])));
        }
    }
    for (const [key, clock] of clocks) if (!now.has(key)) {
        clearInterval(clock);
        clocks.delete(key);
    }
}

listen("compositionstart", () => { composing = true; });
listen("compositionend", event => { composing = false; quiet(); typing({ type: "input", target: event.target }); });
// Only the main button clicks, and a menu can take the end of a press.
listen("pointerdown", event => { pressing = event.button === 0; }, true);
// The click comes right after the button is let go.
listen("pointerup pointercancel contextmenu", () => setTimeout(() => { pressing = false; quiet(); }), true);

// ---- More -------------------------------------------------------------------

// Dragging, dropped files and links live in a file of their own, which only a
// page that has them asks for.
let more = null;
const visit = (url, back) => more?.linked() ? push({ visit: url, back }) : location.assign(url);
function widen() {
    if (more || !document.querySelector("[data-drag],[data-drop],[data-links]")) return;
    more = {
        linked: () => false,
        ready: import("MORE").then(({ start }) => {
            more = { ...more, ...start({ heard, fire, arrive, visit, within, morph, controls, setValue, defaultOf, attribute, put, removeAttribute, closest, select, nodeType, shown: () => here, release: () => { pressing = false; } }) };
        }, reportError),
    };
}

// A page has come. When the browser went back to it, it is as it first was: it
// gets what it kept, and what runs once on a page has run.
function arrive(back) {
    page++;
    here = address();
    const kept = back && history.state?.live;
    for (const [id, text] of kept || []) {
        const field = base(id)?.querySelector("input[name=_seal]");
        if (field) field.value = text;
    }
    started = new WeakSet(kept ? listening() : []);
    ran = new WeakMap();
    settle(false);
    if (kept) push({ id: "", call: "", fields: [["_call", ""]], sent: new Map() });
    else remember();
}
arrive(performance.getEntriesByType("navigation")[0]?.type === "back_forward");
