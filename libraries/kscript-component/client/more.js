// The part of the client that only a page with `drag=`, `data-drop` or
// `component.links()` asks for. It uses what component.js gives it.
const TIMEOUT = 30000;

export function start(client) {
const { heard, fire, arrive, visit, within, shown, morph, controls, setValue, defaultOf, attribute, put, removeAttribute, closest, select, nodeType, release } = client;

// ---- Dragging ---------------------------------------------------------------

let dragged = null;
const kindOf = node => attribute(node, "data-drag");
// The lists and places that take this kind, and what each holds of it.
const takes = (node, kind) => heard(node).find(on => ["sort", "drop"].includes(on.type) && on.kind === kind);
const taking = (target, kind) => {
    let node = target && closest(target, "[data-on]");
    while (node && !takes(node, kind)) node = node.parentElement && closest(node.parentElement, "[data-on]");
    return node;
};
const items = (list, kind) => select(list, "[data-drag]").filter(item => kindOf(item) === kind && taking(item, kind) === list);

// The place among the others: rows are read as lines, and a line from left to right.
function placeAt(others, x, y) {
    const boxes = others.map(item => item.getBoundingClientRect());
    const beside = boxes.length > 1 && boxes[0].top < boxes[1].bottom && boxes[1].top < boxes[0].bottom;
    const before = box => beside ? y > box.bottom || (y > box.top && x > box.left + box.width / 2) : y > box.top + box.height / 2;
    return boxes.filter(before).length;
}

function mark(list, at) {
    for (const node of document.querySelectorAll("[data-over],[data-before],[data-after]")) if (node !== list) for (const name of ["data-over", "data-before", "data-after"]) removeAttribute(node, name);
    if (!list) return;
    put(list, "data-over", "");
    if (at === undefined) return;
    const others = items(list, kindOf(dragged)).filter(item => item !== dragged);
    if (others[at]) put(others[at], "data-before", "");
    else if (others.length) put(others[at - 1], "data-after", "");
}

document.addEventListener("dragstart", event => {
    const node = nodeType(event.target) === 1 && closest(event.target, "[data-drag]");
    if (!node || node !== event.target) return;
    dragged = node;
    release();
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData("text/plain", attribute(node, "data-item"));
    put(node, "data-dragging", "");
});
const over = event => {
    if (!dragged) return;
    // An update has taken it away meanwhile.
    if (!dragged.isConnected) {
        dragged = null;
        return mark();
    }
    const kind = kindOf(dragged);
    const list = taking(event.target, kind);
    if (!list) return mark();
    event.preventDefault();
    const on = takes(list, kind);
    const at = on.type === "sort" ? placeAt(items(list, kind).filter(item => item !== dragged), event.clientX, event.clientY) : undefined;
    mark(list, at);
    if (event.type === "drop") fire(list, on, { item: attribute(dragged, "data-item"), ...(at === undefined ? within(list, event.clientX, event.clientY) : { at }) });
};
for (const type of ["dragover", "drop"]) document.addEventListener(type, over);
document.addEventListener("dragend", () => {
    if (dragged) removeAttribute(dragged, "data-dragging");
    dragged = null;
    mark();
});

// Alt and an arrow do the same without a pointer: up and down in its list, left
// and right to the list before or after it.
document.addEventListener("keydown", event => {
    const node = event.target;
    const step = { ArrowUp: -1, ArrowDown: 1, ArrowLeft: -1, ArrowRight: 1 }[event.key];
    if (!event.altKey || !step || nodeType(node) !== 1 || kindOf(node) === null) return;
    const kind = kindOf(node);
    const own = taking(node, kind);
    const lists = [...document.querySelectorAll("[data-on]")].filter(list => takes(list, kind));
    const beside = event.key === "ArrowLeft" || event.key === "ArrowRight";
    const list = beside ? lists[lists.indexOf(own) + step] : own;
    if (!list || (beside && !own && step < 0)) return;
    event.preventDefault();
    const on = takes(list, kind);
    const there = items(list, kind);
    const at = beside ? there.length : there.indexOf(node) + step;
    if (!beside && (on.type !== "sort" || at < 0 || at >= there.length)) return;
    const box = list.getBoundingClientRect();
    fire(list, on, { item: attribute(node, "data-item"), ...(on.type === "sort" ? { at } : within(list, box.left + box.width / 2, box.top + box.height / 2)) });
    say(`${at + 1} / ${there.length + (beside ? 1 : 0)}`);
});

// Says the new place to a screen reader. The style is set by script, as the
// page's policy allows none in the markup.
let speaker = null;
function say(text) {
    if (!speaker?.isConnected) {
        speaker = document.createElement("p");
        put(speaker, "role", "status");
        Object.assign(speaker.style, { position: "fixed", width: "1px", height: "1px", overflow: "hidden", clipPath: "inset(50%)" });
        document.body.append(speaker);
    }
    speaker.textContent = text;
}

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

// ---- Going on ---------------------------------------------------------------

const linked = () => document.querySelector("[data-links]");

// The styles and scripts of a page. They stay loaded, and no update runs one.
const files = page => String(select(page, "link[rel=stylesheet],script[src]").map(part => attribute(part, "href") ?? attribute(part, "src")));
const loaded = files(document.documentElement);

// Within the site the next page comes without a full load. It waits in the queue
// of the presses, so that nothing is lost on the way.
async function open({ visit: url, back }) {
    let answer = null;
    try { answer = await fetch(url, { headers: { Accept: "text/html" }, signal: AbortSignal.timeout(TIMEOUT) }); } catch { /* The browser says what is wrong. */ }
    const html = answer?.headers.get("content-type")?.startsWith("text/html") && !answer.headers.get("content-disposition");
    if (answer && !html) answer.body?.cancel();
    const next = html && new DOMParser().parseFromString(await answer.text(), "text/html");
    // Another site, a file, or a page of another kind: the browser goes there.
    if (!next || new URL(answer.url).origin !== location.origin || !next.querySelector("[data-links]") || files(next.documentElement) !== loaded) return location.assign(url);
    if (!back) {
        history.replaceState({ ...history.state, top: scrollY }, "");
        history.pushState({}, "", answer.url + new URL(url, location.href).hash);
    }
    document.title = next.title;
    document.documentElement.lang = next.documentElement.lang;
    for (const part of select(next.body, "script,style")) part.remove();
    morph(document.body, document.importNode(next.body, true));
    for (const control of controls(document.body)) setValue(control, defaultOf(control));
    const target = location.hash && document.getElementById(decodeURIComponent(location.hash.slice(1)));
    if (target) target.scrollIntoView();
    else scrollTo(0, history.state?.top ?? 0);
    const start = ["[autofocus]", "h1", "main", "body"].map(what => document.querySelector(what)).find(Boolean);
    if (!start.matches("[autofocus]")) put(start, "tabindex", "-1");
    start.focus({ preventScroll: true });
    arrive(back);
}

document.addEventListener("click", event => {
    const link = nodeType(event.target) === 1 && closest(event.target, "a[href]");
    if (!link || !linked() || event.defaultPrevented || event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    if (link.origin !== location.origin || link.hasAttribute("download") || (link.target && link.target !== "_self") || closest(link, "[data-full]")) return;
    if (link.hash && link.pathname + link.search === shown()) return;
    event.preventDefault();
    visit(link.href);
});
addEventListener("popstate", () => { if (location.pathname + location.search !== shown()) visit(location.href, true); });

return { linked, open };
}
