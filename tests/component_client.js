// The browser cases of component_client.py, which passes the running server on
// stdin. Failures are made on the wire, so the server and the client are the
// real ones. Messages are compared with the attributes that carry them.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { DatabaseSync } = require("node:sqlite");
const { chromium } = require("playwright");

const { origin, database, client, sessions } = JSON.parse(fs.readFileSync(0, "utf8"));
const db = new DatabaseSync(database, { timeout: 5000 });
const [scripted, plain] = sessions;

const ownerOf = session => db.prepare("SELECT owner FROM sessions WHERE cookie = ?").get("session=" + session).owner;
const row = (session, id) => ({ ...db.prepare("SELECT label, count, revision FROM counters WHERE owner = ? AND id = ?").get(ownerOf(session), id) });
// Another tab, another person or another process.
const elsewhere = (session, id, label) =>
    db.prepare("UPDATE counters SET label = ?, revision = revision + 1 WHERE owner = ? AND id = ?").run(label, ownerOf(session), id);

const region = (page, id) => page.locator(`[data-live-key="${id}"]`);
const name = (page, id) => region(page, id).getByLabel("Name");
const count = (page, id) => region(page, id).getByRole("button", { name: /Count is/ });
const rename = (page, id) => region(page, id).getByRole("button", { name: "Rename" });
const focused = locator => locator.evaluate(node => document.activeElement === node);

async function said(page, id, outcome) {
    await page.waitForFunction(([id, outcome]) => {
        const node = document.querySelector(`[data-live-key="${id}"]`);
        const text = node.querySelector("[data-live-status]").textContent;
        return text !== "" && text === node.getAttribute("data-live-" + outcome);
    }, [id, outcome]);
    // Loading always ends: nothing stays busy or disabled.
    assert.equal(await region(page, id).getAttribute("aria-busy"), null);
    assert.equal(await region(page, id).locator("[aria-disabled]").count(), 0);
}

async function open(browser, session, options) {
    const context = await browser.newContext(options);
    context.setDefaultTimeout(5000);
    await context.addCookies([{ name: "session", value: session, url: origin }]);
    const page = await context.newPage();
    page.faults = [];
    page.posts = [];
    page.on("pageerror", error => page.faults.push(String(error)));
    page.on("console", message => { if (/Content Security Policy/i.test(message.text())) page.faults.push(message.text()); });
    page.on("request", request => { if (request.method() === "POST") page.posts.push(request.url()); });
    return page;
}

// Runs `change` with the next POST handled by `answer`.
async function onWire(page, answer, change) {
    const handler = (route, request) => request.method() === "POST" ? answer(route) : route.fallback();
    await page.route("**/live/*", handler);
    try { await change(); } finally { await page.unroute("**/live/*", handler); }
}

async function withScripts(browser) {
    const page = await open(browser, scripted);
    await page.goto(origin);
    await page.evaluate(() => {
        window.sameDocument = true;
        window.saved = [];
        document.addEventListener("component:saved", event => window.saved.push({ target: event.target.id, ...event.detail }));
    });

    // Loading: busy, announced, focus kept, and a double click sends one request.
    let release;
    const held = new Promise(resolve => { release = resolve; });
    await onWire(page, async route => { await held; await route.continue(); }, async () => {
        await name(page, "right").fill("unsaved right");
        await count(page, "left").click();
        assert.equal(await region(page, "left").getAttribute("aria-busy"), "true");
        const status = region(page, "left").locator("[data-live-status]");
        assert.equal(await status.textContent(), await region(page, "left").getAttribute("data-live-saving"));
        assert.equal(await count(page, "left").getAttribute("aria-disabled"), "true");
        assert.ok(await focused(count(page, "left")));
        await count(page, "left").click({ force: true });
        await rename(page, "left").click({ force: true });
        // The other component is not held up by this one.
        assert.equal(await region(page, "right").getAttribute("aria-busy"), null);
        release();
        await said(page, "left", "saved");
    });
    assert.deepEqual(row(scripted, "left"), { label: "Tea", count: 1, revision: 1 });
    assert.equal(page.posts.length, 1);
    // The refused click still moved the focus. It stays where the user put it.
    assert.ok(await focused(rename(page, "left")));
    assert.deepEqual(await page.evaluate(() => window.saved), [{ target: "live-left", id: "left", action: "increment", revision: "1" }]);
    assert.equal(await name(page, "right").inputValue(), "unsaved right");

    // Focus: a draft and its selection stay while another action is saved.
    await name(page, "left").fill("draft name");
    await name(page, "left").evaluate(node => node.setSelectionRange(2, 5, "backward"));
    await name(page, "left").evaluate(node => { window.before = node; });
    await count(page, "left").evaluate(node => node.form.requestSubmit(node));
    await said(page, "left", "saved");
    assert.deepEqual(await name(page, "left").evaluate(node =>
        [node === window.before, node === document.activeElement, node.value, node.selectionStart, node.selectionEnd, node.selectionDirection]),
        [true, true, "draft name", 2, 5, "backward"]);
    assert.equal(row(scripted, "left").label, "Tea");

    // What is typed while saving is a new edit. What was sent is the saved value.
    await onWire(page, async route => { await name(page, "left").pressSequentially("!"); await route.continue(); }, async () => {
        await name(page, "left").fill("Green tea");
        await name(page, "left").press("Enter");
        await said(page, "left", "saved");
    });
    assert.equal(row(scripted, "left").label, "Green tea");
    assert.equal(await name(page, "left").inputValue(), "Green tea!");
    await name(page, "left").fill("  Mint  ");
    await rename(page, "left").click();
    await said(page, "left", "saved");
    assert.equal(await name(page, "left").inputValue(), "Mint");

    // Conflict: the latest state with the draft kept. Trying again saves it once.
    elsewhere(scripted, "left", "Changed elsewhere");
    await name(page, "left").fill("Mine");
    let revision = row(scripted, "left").revision;
    await rename(page, "left").click();
    await said(page, "left", "conflict");
    assert.equal(row(scripted, "left").revision, revision);
    assert.match(await count(page, "left").textContent(), /^Changed elsewhere/);
    assert.equal(await name(page, "left").inputValue(), "Mine");
    await rename(page, "left").click();
    await said(page, "left", "saved");
    assert.deepEqual([row(scripted, "left").label, row(scripted, "left").revision], ["Mine", revision + 1]);

    // Refused input: the field is marked, focused and kept.
    revision = row(scripted, "left").revision;
    await name(page, "left").fill("   ");
    await rename(page, "left").click();
    await said(page, "left", "invalid");
    assert.equal(row(scripted, "left").revision, revision);
    assert.equal(await name(page, "left").getAttribute("aria-invalid"), "true");
    assert.ok(await focused(name(page, "left")) && await name(page, "left").inputValue() === "   ");
    await name(page, "left").fill("Fixed");
    await rename(page, "left").click();
    await said(page, "left", "saved");
    assert.equal(await name(page, "left").getAttribute("aria-invalid"), "false");

    // Retry: the change was saved and the answer was lost. It is read, not repeated.
    let sent = page.posts.length;
    let before = row(scripted, "left");
    const events = await page.evaluate(() => window.saved.length);
    await onWire(page, async route => { await route.fetch(); await route.abort(); }, async () => {
        await count(page, "left").click();
        await said(page, "left", "uncertain");
    });
    assert.equal(page.posts.length, sent + 1);
    assert.deepEqual(row(scripted, "left"), { ...before, count: before.count + 1, revision: before.revision + 1 });
    assert.match(await count(page, "left").textContent(), new RegExp(`${before.count + 1}$`));
    // An event only follows an answer that confirms the change.
    assert.equal(await page.evaluate(() => window.saved.length), events);

    // Retry: the request never arrived, or the server failed. The draft waits.
    for (const answer of [route => route.abort(), route => route.fulfill({ status: 503, contentType: "text/plain", body: "" })]) {
        before = row(scripted, "left");
        await name(page, "left").fill("Later " + before.revision);
        await onWire(page, answer, async () => {
            await rename(page, "left").click();
            await said(page, "left", "uncertain");
        });
        assert.deepEqual(row(scripted, "left"), before);
        assert.equal(await name(page, "left").inputValue(), "Later " + before.revision);
        await rename(page, "left").click();
        await said(page, "left", "saved");
        assert.equal(row(scripted, "left").label, "Later " + before.revision);
    }

    // Offline after the save: what is shown stays, and trying again is a conflict,
    // never a second change.
    before = row(scripted, "left");
    await onWire(page, async route => { await route.fetch(); await page.context().setOffline(true); await route.abort(); }, async () => {
        await count(page, "left").click();
        await said(page, "left", "uncertain");
    });
    await page.context().setOffline(false);
    await count(page, "left").click();
    await said(page, "left", "conflict");
    assert.equal(row(scripted, "left").count, before.count + 1);

    // An older, foreign, repeated or active answer is dropped and the current
    // state is read. Nothing in it runs.
    const current = await (await page.request.get(origin + "/live/left", { headers: { "X-KScript-Component": "left" } })).text();
    const stale = current.replace(/data-live-revision="\d+"/, 'data-live-revision="1"').replace(/Count is \d+/, "Count is 999");
    const newer = current.replace(/data-live-revision="\d+"/, 'data-live-revision="900"').replace(/Count is \d+/, "Count is 999");
    const inside = extra => newer.replace("</section>", extra + "</section>");
    for (const body of [stale, newer.replace('data-live-key="left"', 'data-live-key="right"'), newer + newer, "", "<p>Sign in</p>",
        inside("<script>window.ran = 1</script>"), inside('<img src="x" onerror="window.ran = 1">'), inside('<iframe srcdoc="x"></iframe>'),
        inside('<p data-key="a"></p><p data-key="a"></p>'), newer.replace(/data-live-url="[^"]+"/, 'data-live-url="//evil.invalid"')]) {
        before = row(scripted, "left");
        await onWire(page, route => route.fulfill({ status: 200, contentType: "text/html; charset=utf-8", body }), async () => {
            await count(page, "left").click();
            await said(page, "left", "uncertain");
        });
        assert.match(await count(page, "left").textContent(), new RegExp(`Count is ${before.count}$`), body.slice(0, 60));
        assert.equal(await region(page, "left").getAttribute("data-live-revision"), String(before.revision));
    }
    assert.equal(await page.evaluate(() => window.ran), undefined);

    // Text from a user stays text.
    const hostile = '"><img src=x onerror=ran=1><script>ran=1</script>{x}';
    await name(page, "left").fill(hostile);
    await rename(page, "left").click();
    await said(page, "left", "saved");
    assert.ok((await count(page, "left").textContent()).startsWith(hostile));
    assert.equal(await region(page, "left").locator("img,script").count(), 0);

    // The focused field goes away with the permission. The focus stays in the
    // component.
    db.prepare("UPDATE counters SET editable = 0 WHERE owner = ? AND id = 'left'").run(ownerOf(scripted));
    await name(page, "left").fill("nowhere to go");
    await count(page, "left").evaluate(node => node.form.requestSubmit(node));
    await said(page, "left", "saved");
    assert.equal(await name(page, "left").count(), 0);
    assert.ok(await focused(region(page, "left")));

    // Signed out: refused, nothing written, and the draft next door is kept.
    db.prepare("UPDATE sessions SET cookie = cookie || 'x' WHERE cookie = ?").run("session=" + scripted);
    await rename(page, "right").click();
    await said(page, "right", "refused");
    db.prepare("UPDATE sessions SET cookie = ? WHERE cookie = ?").run("session=" + scripted, "session=" + scripted + "x");
    assert.equal(row(scripted, "right").revision, 0);
    assert.equal(await name(page, "right").inputValue(), "unsaved right");
    assert.equal(await page.evaluate(() => window.sameDocument), true);
    assert.deepEqual(page.faults, []);

    // The policy stops an inline script.
    await page.evaluate(() => document.body.append(Object.assign(document.createElement("script"), { textContent: "window.ran = 1" })));
    assert.equal(await page.evaluate(() => window.ran), undefined);
    await page.context().close();
}

// Shapes the counters do not have, served by the test in place of the server.
async function shapes(browser) {
    const page = await open(browser, scripted);
    const part = (revision, fields, extra = "") => `<section id="live-a" data-live-key="a" data-live-revision="${revision}" data-live-url="/a"
        data-live-saving="1" data-live-saved="2" data-live-conflict="3" data-live-invalid="4" data-live-refused="5" data-live-uncertain="6">
        <form method="post" action="/a">${fields}<button name="_action" value="save">Save</button></form>${extra}<p role="status" data-live-status></p></section>`;
    const document = body => `<!doctype html><meta charset="utf-8"><script type="module" src="/client.js"></script>${body}`;
    let answer = "", posted = [], first = "", reply = {}, latest = "", hang = false;
    await page.route("**/*", (route, request) => {
        const { pathname } = new URL(request.url());
        if (pathname === "/client.js") return route.fulfill({ contentType: "text/javascript", body: fs.readFileSync(client) });
        if (request.method() === "POST") posted.push({ body: request.postData(), fetched: request.headers()["x-kscript-component"] === "a" });
        if (request.method() === "POST") return hang ? undefined : route.fulfill({ contentType: "text/html", body: answer, ...reply });
        return route.fulfill({ contentType: "text/html", body: pathname === "/a" ? latest : document(first) });
    });
    const status = page.locator("[data-live-status]");
    // Playwright cannot drive a form whose inputs hide its DOM methods.
    const put = (field, value) => page.evaluate(([field, value]) => { document.querySelector(`[name=${field}]`).value = value; }, [field, value]);
    const get = (field, property = "value") => page.evaluate(([field, property]) => document.querySelector(`[name=${field}]`)[property], [field, property]);

    // Inputs named like DOM properties, and every kind of control.
    const names = ["action", "attributes", "childNodes", "nodeName", "nodeType", "getAttribute", "querySelectorAll", "insertBefore", "closest", "method"];
    const fields = (value, pick) => names.map(n => `<input name="${n}" value="${value}">`).join("") +
        `<textarea name="notes">${value}</textarea><input type="checkbox" name="on" ${pick ? "checked" : ""}>
        <select name="size"><option value="s">S</option><option value="l" ${pick ? "selected" : ""}>L</option></select>`;
    first = part(1, fields("old", false), "<details><summary>More</summary>x</details>");
    answer = part(2, fields("new", true), "<details><summary>More</summary>y</details>");
    await page.goto(origin + "/shapes");
    await put("notes", "one\ntwo");
    await put("nodeType", "typed");
    await page.locator("summary").click();
    await page.evaluate(() => document.querySelector("button").click());
    await status.getByText("2").waitFor();
    assert.ok(posted[0].fetched);
    const sent = new URLSearchParams(posted[0].body);
    assert.equal(sent.get("notes"), "one\r\ntwo");
    assert.equal(sent.get("_action"), "save");
    assert.deepEqual([...sent.keys()], [...names, "notes", "size", "_action"]);
    for (const n of [...names, "notes"]) assert.equal(await get(n), "new", n);
    assert.ok(await get("on", "checked"));
    assert.equal(await get("size"), "l");
    assert.ok(await page.locator("details").evaluate(node => node.open));

    // Keyed rows keep their drafts when the server reorders and removes them.
    const rows = ids => ids.map(id => `<p data-key="${id}"><input aria-label="${id}" name="${id}" value=""></p>`).join("");
    first = part(1, "", rows(["x", "y", "z"]));
    answer = part(2, "", rows(["z", "w", "x"]));
    await page.goto(origin + "/shapes");
    for (const id of ["x", "y", "z"]) await page.getByLabel(id, { exact: true }).fill("draft " + id);
    await page.getByLabel("x", { exact: true }).focus();
    await page.getByRole("button", { name: "Save" }).evaluate(node => node.form.requestSubmit(node));
    await status.getByText("2").waitFor();
    assert.deepEqual(await page.locator("p input").evaluateAll(all => all.map(node => [node.name, node.value])), [["z", "draft z"], ["w", ""], ["x", "draft x"]]);
    assert.ok(await focused(page.getByLabel("x", { exact: true })));

    // Rows without a key of their own. Item 1 goes away with its draft: neither
    // may reach item 2, whether other rows remain or not.
    const item = (id, scope) => `<li><form method="post" action="/a">${scope}<input type="hidden" name="id" value="${id}">
        <input name="note" aria-label="note ${id}" value=""><button name="_action" value="note">Note</button></form></li>`;
    for (const [scope, before, after] of [["", [1, 2, 3], [2, 3]], ["", [1, 2], [2]],
        ['<input type="hidden" name="_scope" value="a.1">', [1], [2]], ['<input type="hidden" name="_scope" value="a.1">', [1, 2, 3], [3, 2]]]) {
        first = part(1, "", `<ul>${before.map(id => item(id, scope)).join("")}</ul>`);
        answer = part(2, "", `<ul>${after.map(id => item(id, scope)).join("")}</ul>`);
        await page.goto(origin + "/shapes");
        for (const id of before) await page.getByLabel("note " + id).fill("for " + id);
        await page.getByRole("button", { name: "Save" }).click();
        await status.getByText("2").waitFor();
        for (const id of after) {
            const value = await page.getByLabel("note " + id).inputValue();
            assert.ok(value === "" || value === "for " + id, `${value} in ${id}`);
            // The hidden values of a declared component tell its rows apart.
            if (scope && before.includes(id)) assert.equal(value, "for " + id);
        }
    }

    // Only an answer that proves the result changes the page or the message.
    // Each of these is read again from the component's address.
    const press = async (want, given = {}, body = part(2, ""), now = part(5, "")) => {
        first = part(3, "");
        answer = body;
        reply = given;
        latest = now;
        posted = [];
        await page.goto(origin + "/shapes");
        await page.evaluate(() => { window.events = 0; document.addEventListener("component:saved", () => window.events++); });
        await page.getByRole("button", { name: "Save" }).click();
        await status.getByText(want).waitFor({ timeout: 15000 });
        assert.equal(posted.length, 1);
        assert.equal(await page.evaluate(() => window.events), want === "2" ? 1 : 0);
        return page.locator("[data-live-key]").getAttribute("data-live-revision");
    };
    assert.equal(await press("2", {}, part(4, "")), "4");
    assert.equal(await press("6", {}, part(3, "")), "5");
    for (const code of [409, 422]) {
        assert.equal(await press("6", { status: code }), "5");
        assert.equal(await press(code === 409 ? "3" : "4", { status: code }, part(3, "")), "3");
    }
    assert.equal(await press("6", { status: 503 }, "", part(2, "")), "3");
    assert.equal(await press("6", { contentType: "text/plain" }, part(4, "")), "5");
    assert.equal(await press("6", { contentType: "application/json" }, part(4, "")), "5");
    // A redirect is no answer, here or to another site, and nothing posts twice.
    for (const code of [303, 307]) for (const location of ["/a", "http://elsewhere.invalid/a"]) {
        assert.equal(await press("6", { status: code, headers: { location } }, ""), "5");
    }
    for (const tag of ["<iframe></iframe>", "<object></object>", "<embed>", '<base href="/x">', "<meta>", "<link>", "<style></style>",
        "<template></template>", '<input type="image">', '<input type="file">', "<script></script>"]) {
        assert.equal(await press("6", {}, part(4, "", tag)), "5", tag);
    }
    assert.equal(await press("6", {}, part(4, "").replace('url="/a"', 'url="/\t/evil.invalid"')), "5");
    // A server that never answers.
    hang = true;
    assert.equal(await press("6"), "5");
    hang = false;

    // A form that hides a method of the document does not stop an update.
    const hiding = ["importNode", "querySelectorAll", "activeElement"].map(n => `<form name="${n}"></form>`).join("");
    reply = {};
    first = hiding + part(1, "");
    answer = part(2, "");
    await page.goto(origin + "/shapes");
    await page.evaluate(() => Document.prototype.querySelector.call(document, "button").click());
    await page.waitForFunction(() => Document.prototype.querySelector.call(document, "[data-live-status]").textContent === "2");

    // The page can cancel a submit, and can remove a component that is waiting.
    first = part(1, "");
    posted = [];
    await page.goto(origin + "/shapes");
    await page.evaluate(() => document.querySelector("form").addEventListener("submit", event => event.preventDefault()));
    await page.getByRole("button", { name: "Save" }).click();
    await page.waitForTimeout(200);
    assert.equal(posted.length, 0);
    await page.goto(origin + "/shapes");
    await page.evaluate(() => {
        window.events = 0;
        document.addEventListener("component:saved", () => window.events++);
        document.querySelector("button").click();
        document.querySelector("section").remove();
    });
    await page.waitForTimeout(300);
    assert.deepEqual([posted.length, await page.evaluate(() => window.events)], [1, 0]);

    // What the client cannot do safely stays with the browser.
    const regular = part(1, "");
    for (const body of [regular + regular.replace('id="live-a"', 'id="live-b"'), part(1, '<input type="file" name="f">'), regular.replace("<form ", '<form target="_blank" '),
        regular.replace("<form ", '<form enctype="multipart/form-data" '), regular.replace("<button ", '<button formaction="/b" '),
        regular.replace('action="/a"', 'action="http://elsewhere.invalid/a"'), regular.replace('data-live-revision="1"', 'data-live-revision="01"'), regular.replace("data-live-key", "data-other")]) {
        first = body;
        answer = document("<h1>Answered</h1>");
        posted = [];
        await page.goto(origin + "/shapes");
        const opened = body.includes("_blank") ? page.context().waitForEvent("page") : null;
        await page.getByRole("button", { name: "Save" }).first().click();
        if (opened) await (await opened).close();
        else await page.getByRole("heading", { name: "Answered" }).waitFor();
        assert.ok(posted.every(item => !item.fetched));
    }
    assert.deepEqual(page.faults, []);
    await page.context().close();
}

// The same cases with no client: scripts off, or the module fails to load.
async function withoutClient(browser, options, blocked) {
    const page = await open(browser, plain, options);
    if (blocked) await page.route("**/static/component.js", route => route.abort());
    await page.goto(origin);
    const start = row(plain, "left");

    await count(page, "left").click();
    await count(page, "left").getByText(new RegExp(`${start.count + 1}$`)).waitFor();
    assert.equal(page.url(), origin + "/");
    // A reload after a change must not send it again.
    await page.reload();
    assert.equal(row(plain, "left").count, start.count + 1);

    elsewhere(plain, "left", "Changed elsewhere");
    await name(page, "left").fill("Mine");
    let before = row(plain, "left");
    await rename(page, "left").click();
    await page.getByRole("alert").waitFor();
    assert.deepEqual(row(plain, "left"), before);
    assert.match(await count(page, "left").textContent(), /^Changed elsewhere/);
    // The page that reported the conflict can be used to try again.
    await name(page, "left").fill("Mine");
    await rename(page, "left").click();
    await page.waitForURL(origin + "/");
    assert.equal(row(plain, "left").label, "Mine");

    before = row(plain, "left");
    await name(page, "left").fill("   ");
    await rename(page, "left").click();
    await region(page, "left").getByRole("alert").waitFor();
    assert.equal(await name(page, "left").getAttribute("aria-invalid"), "true");
    assert.deepEqual(row(plain, "left"), before);
    await name(page, "left").fill("Tea");
    await rename(page, "left").click();
    await page.waitForURL(origin + "/");
    assert.equal(row(plain, "left").label, "Tea");

    // The answer is lost. The browser reports it, and the page shows the result.
    before = row(plain, "left");
    await onWire(page, async route => { await route.fetch({ maxRedirects: 0 }); await route.abort(); }, async () => {
        await count(page, "left").click();
        await page.waitForURL(url => url.href !== origin + "/", { waitUntil: "commit" }).catch(() => {});
    });
    await page.goto(origin);
    assert.equal(row(plain, "left").count, before.count + 1);
    assert.match(await count(page, "left").textContent(), new RegExp(`${before.count + 1}$`));
    await page.context().close();
}

(async () => {
    const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_EXECUTABLE_PATH });
    try {
        await withScripts(browser);
        await shapes(browser);
        await withoutClient(browser, { javaScriptEnabled: false }, false);
        await withoutClient(browser, {}, true);
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
