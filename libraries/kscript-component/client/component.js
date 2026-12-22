// kscript/component client. Optional: every form it touches is a real POST form
// that works without it. It sends that same form, then puts the server's answer
// in place. It never retries a POST, builds markup or shows a guessed result.
//
// It acts only inside `[data-live-key]`, which `component.enhanced` and
// `component.region` write. Remove this script to turn it off.
const TIMEOUT = 10000;
const REVISION = /^(0|[1-9][0-9]{0,18})$/;
const REGION = "[data-live-key]";
// A region holding any of these keeps the browser's own form handling.
const UNSUPPORTED = "script,iframe,frame,object,embed,base,meta,link,style,template,input[type=file],input[type=image]," + REGION;

// An input called `action` hides that property of its form, and a form called
// `importNode` hides that one of the document. Read both through the prototypes.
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
const selectAll = method(Document, "querySelectorAll");
const importNode = method(Document, "importNode");
const activeElement = getter(Document, "activeElement");
const listen = method(EventTarget, "addEventListener");

// The message line belongs to this client, so an update leaves it alone.
const isStatus = node => nodeType(node) === 1 && attribute(node, "data-live-status") !== null;
const revisionOf = region => BigInt(attribute(region, "data-live-revision"));

// A region this client can replace safely: one address on this site, a plain
// revision, no active content and no repeated identity.
function usable(region) {
    const url = attribute(region, "data-live-url") ?? "";
    if (!url.startsWith("/") || new URL(url, location.href).origin !== location.origin) return false;
    if (!REVISION.test(attribute(region, "data-live-revision") ?? "")) return false;
    if (select(region, UNSUPPORTED).length) return false;
    const seen = new Set();
    for (const node of [region, ...select(region, "*")]) {
        for (const { name, value } of attributes(node)) {
            if (name.startsWith("on")) return false;
            if (name !== "id" && name !== "data-key") continue;
            if (seen.has(name + " " + value)) return false;
            seen.add(name + " " + value);
        }
    }
    return true;
}

// The only region with this key, or null when it is missing, repeated or not
// usable.
function find(scope, key) {
    const found = [...selectAll(scope, REGION)].filter(node => attribute(node, "data-live-key") === key);
    return found.length === 1 && usable(found[0]) ? found[0] : null;
}

async function ask(url, key, body) {
    const response = await fetch(url, {
        method: body ? "POST" : "GET",
        body,
        headers: { Accept: "text/html", "X-KScript-Component": key },
        mode: "same-origin",
        credentials: "same-origin",
        cache: "no-store",
        // A redirect says nothing about the change, and a 307 would post again.
        redirect: "error",
        signal: AbortSignal.timeout(TIMEOUT),
    });
    const html = (response.headers.get("content-type") ?? "").startsWith("text/html");
    const text = await response.text();
    // Scripts in a parsed document never run.
    const region = html ? find(new DOMParser().parseFromString(text, "text/html"), key) : null;
    return { status: response.status, region };
}

// Send once. Only an answer that proves the result counts. Otherwise read the
// current state, because the first request may still have been saved.
async function exchange(region, key, url, body) {
    const before = revisionOf(region);
    try {
        const { status, region: next } = await ask(url, key, body);
        if (status === 200 && next && revisionOf(next) > before) return { outcome: "saved", next };
        if (status === 409 && next && revisionOf(next) >= before) return { outcome: "conflict", next };
        if (status === 422 && next && revisionOf(next) >= before) return { outcome: "invalid", next };
        if (status >= 400 && status < 500 && ![408, 409, 422].includes(status)) return { outcome: "refused", next: null };
    } catch { /* No answer. Fall through. */ }
    try {
        const { status, region: next } = await ask(attribute(region, "data-live-url"), key);
        if (status === 200 && next && revisionOf(next) >= before) return { outcome: "uncertain", next };
    } catch { /* Still no answer. Keep what is shown. */ }
    return { outcome: "uncertain", next: null };
}

const controls = scope => [...select(scope, "input,textarea,select")];
const checkable = control => control.type === "checkbox" || control.type === "radio";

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
    return checkable(control) ? String(control.defaultChecked) : control.defaultValue;
}

function setValue(control, value) {
    if (valueOf(control) === value) return;
    if (control.localName === "select") {
        const chosen = JSON.parse(value);
        for (const option of control.options) option.selected = chosen.includes(option.value);
    } else if (checkable(control)) control.checked = value === "true";
    else control.value = value;
}

const ownKey = node => attribute(node, "data-key") ?? attribute(node, "id");

// What makes an element the same one after an update: its own key, else the
// action of a form or the name of a control. A form of a declared component
// also counts its own hidden values, such as the ID of a row.
function label(node) {
    const name = nodeName(node);
    if (nodeType(node) !== 1) return name;
    const own = ownKey(node);
    if (own !== null) return `${name} key ${own}`;
    const field = attribute(node, "name") ?? "";
    const value = attribute(node, "value") ?? "";
    if (name === "FORM") {
        const hidden = [...select(node, "input[type=hidden]")].map(input => [attribute(input, "name"), attribute(input, "value")]);
        const declared = hidden.some(([key]) => key === "_scope");
        const kept = hidden.filter(([key]) => key === "_action" || (declared && key !== "_scope" && key !== "_token"));
        return `${name} ${JSON.stringify(kept)} ${attribute(node, "action") ?? ""}`;
    }
    if (name === "INPUT") return `${name} ${node.type} ${field} ${checkable(node) ? value : ""}`;
    if (name === "BUTTON") return `${name} ${field} ${value}`;
    if (name === "OPTION") return `${name} ${node.value}`;
    return name === "TEXTAREA" || name === "SELECT" ? `${name} ${field}` : name;
}

const editable = node => nodeType(node) !== 1 ? [] : [node, ...select(node, "*")].filter(part =>
    ["INPUT", "TEXTAREA", "SELECT"].includes(nodeName(part)) && attribute(part, "type") !== "hidden");

// The labels of two lists of siblings. Where siblings share one and hold inputs,
// what they hold tells them apart. If it cannot, they get none and are replaced,
// so a draft is lost rather than moved to another record.
function identify(...lists) {
    const names = new Map(lists.flat().map(node => [node, label(node)]));
    const repeated = () => {
        const found = new Set();
        for (const list of lists) {
            const seen = new Set();
            for (const node of list) (seen.has(names.get(node)) ? found : seen).add(names.get(node));
        }
        return node => found.has(names.get(node)) && nodeType(node) === 1 && ownKey(node) === null && editable(node).length > 0;
    };
    const settle = change => {
        const unclear = repeated();
        for (const node of [...names.keys()].filter(unclear)) names.set(node, change(node));
    };
    settle(node => `${label(node)} holds ${JSON.stringify([...select(node, "form"), ...editable(node)].map(label))}`);
    settle(() => null);
    return names;
}

function morph(from, to) {
    if (nodeType(from) !== 1) {
        if (from.nodeValue !== to.nodeValue) from.nodeValue = to.nodeValue;
        return;
    }
    // Opening a `<details>` is the user's choice, so an update never undoes it.
    const held = name => name === "open" && nodeName(from) === "DETAILS";
    for (const { name } of [...attributes(from)]) if (attribute(to, name) === null && !held(name)) removeAttribute(from, name);
    for (const { name, value } of attributes(to)) if (attribute(from, name) !== value) setAttribute(from, name, value);
    const old = [...childNodes(from)].filter(node => !isStatus(node));
    const fresh = [...childNodes(to)].filter(node => !isStatus(node));
    const names = identify(old, fresh);
    const waiting = new Map();
    for (const node of old) waiting.set(names.get(node), [...(waiting.get(names.get(node)) ?? []), node]);
    const plan = fresh.map(node => ({ node, kept: names.get(node) === null ? undefined : waiting.get(names.get(node))?.shift() }));
    for (const rest of waiting.values()) for (const node of rest) removeChild(from, node);
    let at = [...childNodes(from)].find(node => !isStatus(node)) ?? null;
    for (const { node, kept } of plan) {
        if (kept) morph(kept, node);
        const placed = kept ?? node;
        if (placed === at) at = nextSibling(at);
        else insertBefore(from, placed, at);
    }
}

function selectionOf(control) {
    try {
        return control.selectionStart === null || control.selectionStart === undefined ? null
            : [control.selectionStart, control.selectionEnd, control.selectionDirection];
    } catch { return null; }
}

function focusRegion(region) {
    setAttribute(region, "tabindex", "-1");
    region.focus({ preventScroll: true });
}

// Put the server's markup in place. Keep the focused element, its selection and
// every edit that has not been saved. `sent` holds the values of a saved form.
function update(region, next, sent) {
    const active = region.contains(activeElement(document)) ? activeElement(document) : null;
    const range = active && selectionOf(active);
    const drafts = new Map();
    for (const control of controls(region)) {
        const value = valueOf(control);
        if (value !== defaultOf(control) && sent?.get(control) !== value) drafts.set(control, value);
    }
    morph(region, importNode(document, next, true));
    for (const control of controls(region)) setValue(control, drafts.get(control) ?? defaultOf(control));
    if (!active) return;
    if (region.contains(active)) {
        if (activeElement(document) !== active) active.focus({ preventScroll: true });
        if (activeElement(document) === active) {
            const now = range && selectionOf(active);
            if (now && now.some((part, i) => part !== range[i])) active.setSelectionRange(...range);
            return;
        }
    }
    focusRegion(region);
}

function announce(region, outcome) {
    const status = [...childNodes(region)].find(isStatus);
    if (status) status.textContent = outcome ? attribute(region, `data-live-${outcome}`) ?? "" : "";
}

const busy = new Set();

async function send(region, key, url, form, body) {
    const action = body.get("_action") ?? "";
    const sent = new Map(controls(form).map(control => [control, valueOf(control)]));
    // `disabled` would drop the focus, so mark the buttons and refuse a second
    // submit in the listener.
    const buttons = [...select(region, "button,input[type=submit]")].map(node => [node, attribute(node, "aria-disabled")]);
    for (const [node] of buttons) setAttribute(node, "aria-disabled", "true");
    setAttribute(region, "aria-busy", "true");
    announce(region, "saving");
    let result = { outcome: "uncertain", next: null };
    try {
        result = await exchange(region, key, url, body);
    } finally {
        removeAttribute(region, "aria-busy");
        for (const [node, was] of buttons) {
            if (was === null) removeAttribute(node, "aria-disabled");
            else setAttribute(node, "aria-disabled", was);
        }
        busy.delete(key);
    }
    if (!region.isConnected) return;
    const { outcome, next } = result;
    try {
        if (next) update(region, next, outcome === "saved" ? sent : null);
    } catch (error) {
        // Never leave the progress message, or claim a result that is not shown.
        announce(region, "uncertain");
        throw error;
    }
    announce(region, outcome);
    if (outcome === "invalid" && region.contains(activeElement(document))) {
        select(region, "[aria-invalid=true]")[0]?.focus();
    }
    if (outcome === "saved") {
        region.dispatchEvent(new CustomEvent("component:saved", {
            bubbles: true, detail: { id: key, action, revision: attribute(region, "data-live-revision") },
        }));
    }
}

// The address and body the browser would have sent, or null to leave this form
// to the browser.
function submission(form, button) {
    const plain = (node, name, allowed) => allowed.includes((attribute(node, name) ?? "").toLowerCase());
    if (!plain(form, "method", ["post"]) || !plain(form, "target", ["", "_self"])) return null;
    if (!plain(form, "enctype", ["", "application/x-www-form-urlencoded"])) return null;
    if (button && ["formaction", "formmethod", "formtarget", "formenctype"].some(name => attribute(button, name) !== null)) return null;
    const url = new URL(attribute(form, "action") || location.href, location.href);
    if (url.origin !== location.origin) return null;
    const body = new URLSearchParams();
    const lines = text => text.replace(/\r\n?|\n/g, "\r\n");
    for (const [name, value] of new FormData(form)) {
        if (typeof value !== "string") return null;
        body.append(lines(name), lines(value));
    }
    const pressed = button && attribute(button, "name");
    if (pressed) body.append(pressed, attribute(button, "value") ?? "");
    return { url: url.href, body };
}

listen(document, "submit", event => {
    const form = event.target;
    const region = closest(form, REGION);
    if (event.defaultPrevented || !region) return;
    const key = attribute(region, "data-live-key");
    // One change at a time for each component. This also absorbs a double click.
    if (busy.has(key)) {
        event.preventDefault();
        return;
    }
    if (find(document, key) !== region) return;
    const sending = submission(form, event.submitter);
    if (!sending) return;
    event.preventDefault();
    busy.add(key);
    send(region, key, sending.url, form, sending.body);
});
