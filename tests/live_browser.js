// The browser cases of live.py, which passes the running server on stdin. The
// server and the client are the real ones. Delays and lost answers are made on
// the wire. BROWSERS picks from chromium, firefox and webkit.
const assert = require("node:assert/strict");
const { spawnSync } = require("node:child_process");
const fs = require("node:fs");
const http = require("node:http");
const path = require("node:path");
const playwright = require("playwright");

const { origin, folder } = JSON.parse(fs.readFileSync(0, "utf8"));
const component = (page, id) => page.locator(`#live-${id}`);
const focused = locator => locator.evaluate(node => document.activeElement === node);
const LIVE = /[?&]_live=/;

async function until(check, what) {
    for (let i = 0; i < 100; i++) {
        if (await check()) return;
        await new Promise(done => setTimeout(done, 50));
    }
    assert.fail(what);
}

// What the pages of a case asked and got, told when the case fails: a load that
// times out says nothing about where it stopped.
const trail = [];
let last;
function record(page, id) {
    last = page;
    const note = what => trail.push(`${new Date().toISOString()} page ${id}: ${what}`);
    const asked = request => `${request.method()} ${request.url()}`;
    page.on("request", request => note(`asks ${asked(request)}`));
    page.on("response", response => note(`answered ${response.status()} ${asked(response.request())}`));
    page.on("requestfinished", request => note(`finished ${asked(request)}`));
    page.on("requestfailed", request => note(`failed ${asked(request)}: ${request.failure()?.errorText}`));
    page.on("framenavigated", frame => note(`navigated to ${frame.url()}`));
    page.on("domcontentloaded", () => note("domcontentloaded"));
    page.on("load", () => note("load"));
    page.on("console", message => note(`console: ${message.text()}`));
}

// What the document says of itself, whatever Playwright has heard of it.
const itself = page => Promise.race([
    page.evaluate(() => [location.href, document.readyState]).catch(error => [error.message]),
    new Promise(done => setTimeout(done, 3000, ["no answer in 3 s"]).unref()),
]);

// Whether the server answers right now, and on Linux what its connections hold:
// bytes that wait in Recv-Q of its side have arrived and were not read.
async function told() {
    console.error(trail.slice(-60).join("\n"));
    const answer = await new Promise(done => {
        const asked = http.get(origin + "/text", reply => { reply.resume(); done(reply.statusCode); });
        asked.setTimeout(5000, () => asked.destroy(new Error("no answer in 5 s")));
        asked.on("error", error => done(error.message));
    });
    console.error("the server, asked now:", answer);
    if (last && !last.isClosed()) console.error("the page, asked now:", last.url(), await itself(last));
    if (process.platform === "linux") {
        const port = new URL(origin).port;
        const lines = String(spawnSync("ss", ["-tanpo"]).stdout ?? "").split("\n");
        console.error(lines.filter(line => line.includes(`:${port}`)).join("\n"));
    }
}

let pages = 0;

// Without the client, a click or a key that sends a form loads another page. A key
// does not wait for it, so nothing is asked of the page before the new one is there.
const loads = (page, act) => Promise.all([page.waitForEvent("load"), act()]);

async function open(browser, at, options, again = true) {
    const context = await browser.newContext(options);
    context.setDefaultTimeout(8000);
    const page = await context.newPage();
    record(page, ++pages);
    page.faults = [];
    page.posts = [];
    page.on("pageerror", error => page.faults.push(String(error)));
    // Firefox asks for an icon by itself, which the policy refuses.
    page.on("console", message => {
        if (/Content.Security.Policy/i.test(message.text()) && !message.text().includes("/favicon.ico")) {
            // A case can navigate several more times before done() checks
            // the faults, pushing the offending document out of the trail.
            page.faults.push({ message: message.text(), page: page.url(), source: message.location(), recent: trail.slice(-6) });
        }
    });
    page.on("request", request => { if (request.method() === "POST") page.posts.push(request); });
    try {
        if (browser.browserType().name() === "firefox") {
            // Let Firefox finish setting up the blank tab before starting
            // navigation. Otherwise Playwright can miss the first commit
            // and block all later clicks, even on a complete document.
            if (options?.javaScriptEnabled === false) {
                // Without scripts Firefox never invokes animation callbacks.
                await page.waitForLoadState("networkidle");
            } else {
                await page.waitForLoadState();
                await page.waitForFunction(() => new Promise(done => {
                    requestAnimationFrame(() => requestAnimationFrame(() => done(true)));
                }));
            }
            // Firefox can lose the commit notification even after HTTP 200
            // and a complete document. Observe the navigation response itself.
            const url = origin + at;
            const [response] = await Promise.all([
                page.waitForResponse(reply => reply.url() === url &&
                    reply.request().isNavigationRequest() && reply.frame() === page.mainFrame()),
                options?.javaScriptEnabled === false
                    ? page.goto(url, { waitUntil: "commit" })
                    : page.evaluate(destination => { setTimeout(() => location.assign(destination), 0); }, url),
            ]);
            assert.equal(response?.status(), 200);
            await page.waitForFunction(url => location.href === url &&
                document.readyState === "complete" &&
                performance.getEntriesByType("navigation")[0]?.loadEventEnd > 0, origin + at);
        } else {
            await page.goto(origin + at);
        }
    } catch (error) {
        // Playwright's Firefox now and then misses the first load of a new page:
        // the document is there and complete, and Playwright has not heard of
        // the navigation, or of its load only. That page stays so, and another
        // one does the case. A document is complete only after it has loaded, so
        // a page that the server did not answer, or did not finish, still fails.
        const [href, state] = await itself(page);
        if (!again || !(error instanceof playwright.errors.TimeoutError) ||
            href !== origin + at || state !== "complete") throw error;
        console.log("Playwright missed a load, so the page is opened again", { at });
        await context.close();
        return open(browser, at, options, false);
    }
    return page;
}

async function done(page) {
    assert.deepEqual(page.faults, []);
    await page.context().close();
}

const text = (page, selector) => page.locator(selector).textContent();
const counts = page => page.getByRole("button", { name: /Count is/ }).allTextContents();

const parts = require("./live_parts_browser.js")({ origin, open, done, until, loads, text, component, focused, LIVE });

async function presses(browser) {
    const page = await open(browser, "/");
    await page.evaluate(() => { window.same = document.querySelector("#live-counter-1 button[value=add]"); });
    const first = component(page, "counter-1").getByRole("button");
    // Three quick clicks count three, each from the answer of the last.
    await page.route(LIVE, async route => { await new Promise(done => setTimeout(done, 150)); await route.fallback(); });
    await first.click();
    await first.click();
    await first.click();
    await until(async () => (await counts(page))[0] === "Count is 3", "three clicks");
    await page.unroute(LIVE);
    // The keyboard does the same, and the focus stays where it was.
    await first.focus();
    await page.keyboard.press("Enter");
    await page.keyboard.press("Space");
    await until(async () => (await counts(page))[0] === "Count is 5", "the keyboard");
    assert.ok(await focused(first));
    assert.ok(await page.evaluate(() => window.same === document.querySelector("#live-counter-1 button[value=add]")));
    // The other component keeps its own state through all of it.
    await component(page, "counter-2").getByRole("button").click();
    await until(async () => (await counts(page)).join() === "Count is 5,Count is 6", "both components");
    assert.equal(await component(page, "counter-1").getAttribute("aria-busy"), null);

    // Away and back: the browser draws the page as it was.
    await page.goto(origin + "/basket");
    await page.goBack();
    await until(async () => (await counts(page)).join() === "Count is 5,Count is 6", "the back button");

    // A lost answer is said, and nothing is sent again.
    const sent = page.posts.length;
    await page.route(LIVE, route => route.abort());
    await first.click();
    const failed = component(page, "counter-1").locator("[data-show=failed]");
    await until(() => failed.isVisible(), "the failure");
    assert.equal(await failed.getAttribute("role"), "alert");
    assert.equal(page.posts.length, sent + 1);
    await page.unroute(LIVE);
    await first.click();
    await until(async () => (await counts(page))[0] === "Count is 6", "a press after a failure");
    assert.ok(await failed.isHidden());
    await done(page);
}

async function lists(browser) {
    const page = await open(browser, "/basket");
    const remove = name => page.getByRole("button", { name: "Remove " + name });
    // A row that moves takes the focus with it.
    const lift = page.getByRole("button", { name: "Lift Cheese" });
    await lift.press("Enter");
    await until(async () => (await page.getByRole("listitem").first().textContent()).startsWith("Cheese"), "the order");
    assert.ok(await focused(lift));
    await remove('Apple & "pear"').click();
    await until(async () => (await text(page, "#last")) === 'Apple & "pear" of Bo', "the values of the button");
    assert.equal(await page.getByRole("listitem").count(), 2);
    // Two quick presses on one row: the second no longer has a button.
    await page.route(LIVE, async route => { await new Promise(done => setTimeout(done, 200)); await route.fallback(); });
    const sent = page.posts.length;
    await remove("Bread").dblclick();
    await until(async () => (await page.getByRole("listitem").count()) === 1, "the row");
    await page.waitForTimeout(400);
    assert.equal(page.posts.length, sent + 1);
    // Its button had the focus, so the component takes it.
    assert.ok(await focused(component(page, "basket-1")));
    await done(page);
}

async function typing(browser) {
    const page = await open(browser, "/search");
    const field = page.getByRole("searchbox", { name: "Search" });
    await field.focus();
    await page.keyboard.type("bre", { delay: 20 });
    await until(async () => (await text(page, "#count")) === "1 found", "the search");
    assert.equal(page.posts.length, 1);
    assert.ok(await focused(field));
    await until(() => page.url() === origin + "/search?query=bre", "the address");
    // What is typed while an answer is under way stays.
    await page.route(LIVE, async route => { await new Promise(done => setTimeout(done, 400)); await route.fallback(); });
    // The answer to an earlier word already writes the whole word into the address.
    const lastSent = page.waitForResponse(response => LIVE.test(response.url())
        && new URLSearchParams(response.request().postData() ?? "").get("_set.query") === "bread");
    lastSent.catch(() => {});
    await page.keyboard.type("a");
    await page.waitForTimeout(350);
    await page.keyboard.type("d");
    await page.waitForTimeout(300);
    assert.equal(await field.inputValue(), "bread");
    await until(() => page.url() === origin + "/search?query=bread", "the last word");
    // Removing the route while that request starts can leave it unanswered, and then nothing later is sent.
    await (await lastSent).finished();
    await page.unroute(LIVE);
    // A choice and a tick apply at once.
    await page.getByRole("combobox", { name: "Sort" }).selectOption("name");
    await until(async () => (await text(page, "#sort")) === "name false", "the choice");
    await page.getByRole("checkbox", { name: "Exact" }).check();
    await until(async () => (await text(page, "#sort")) === "name true", "the tick");
    assert.equal(await text(page, "#count"), "0 found");
    await page.getByRole("checkbox", { name: "Exact" }).uncheck();
    await until(async () => (await text(page, "#sort")) === "name false", "no tick");
    // Enter searches at once, and presses no button of the component.
    await field.fill("che");
    await field.press("Enter");
    await until(() => page.url() === origin + "/search?query=che", "Enter");
    await field.fill("");
    await until(() => page.url() === origin + "/search", "an empty search");
    // The address shows the same search to somebody else.
    await page.goto(origin + "/search?query=che");
    assert.equal(await text(page, "#count"), "1 found");
    await done(page);
}

async function forms(browser) {
    const page = await open(browser, "/order");
    const title = page.getByRole("textbox", { name: "Title" });
    const seats = page.getByRole("spinbutton", { name: "Seats" });
    const described = async field => page.locator("#" + await field.getAttribute("aria-describedby"));
    // Leaving a field that nobody touched says nothing. A wrong one says so.
    await title.focus();
    await page.keyboard.press("Tab");
    await page.waitForTimeout(150);
    assert.equal(page.posts.length, 0);
    await title.fill("T");
    await page.keyboard.press("Tab");
    await until(async () => (await title.getAttribute("aria-invalid")) === "true", "the check of one field");
    assert.ok(await (await described(title)).isVisible());
    assert.equal(await (await described(title)).getAttribute("aria-live"), "polite");
    assert.equal(await seats.getAttribute("aria-invalid"), null);
    assert.ok(await focused(seats));
    // A refused form keeps every text, and the first wrong field takes the focus.
    await page.getByRole("textbox", { name: "Notes" }).fill("keep me");
    await page.getByRole("checkbox", { name: "Gift" }).check();
    await page.getByRole("button", { name: "Save" }).click();
    await until(async () => (await seats.getAttribute("aria-invalid")) === "true", "the refused form");
    await until(() => focused(title), "the focus on the first problem");
    assert.equal(await page.getByRole("textbox", { name: "Notes" }).inputValue(), "keep me");
    assert.ok(await page.getByRole("checkbox", { name: "Gift" }).isChecked());
    // By keyboard alone.
    await title.fill("Tea");
    await seats.fill("4");
    await page.getByRole("radio", { name: "Small" }).focus();
    await page.keyboard.press("Space");
    await page.getByRole("listbox", { name: "Tags" }).selectOption(["a", "c"]);
    await page.getByRole("checkbox", { name: "Blue" }).focus();
    await page.keyboard.press("Space");
    // A form is sent once, however often its button is pressed.
    await page.route(LIVE, async route => { await new Promise(done => setTimeout(done, 200)); await route.fallback(); });
    const sent = page.posts.length;
    await page.getByRole("button", { name: "Save" }).dblclick();
    await until(() => page.getByText("Saving").isVisible(), "the busy sign");
    await until(async () => (await text(page, "#saved")) !== "", "the saved form");
    assert.equal(await text(page, "#saved"), "Tea|4|null|keep me|true|small|a+c|blue");
    assert.equal(page.posts.length, sent + 1);
    assert.ok(await page.getByText("Saving").isHidden());
    assert.equal(await title.inputValue(), "");
    assert.equal(await page.getByRole("textbox", { name: "Notes" }).inputValue(), "");
    assert.ok(!await page.getByRole("checkbox", { name: "Gift" }).isChecked());
    assert.equal(await page.locator("[aria-invalid]").count(), 0);
    await done(page);
}

async function files(browser, name) {
    const page = await open(browser, "/photos");
    const input = page.getByLabel("Photo");
    const png = size => Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 13, 10, 26, 10]), Buffer.alloc(size)]);
    const send = page.getByRole("button", { name: "Send" });
    await page.getByLabel("Caption").fill("Sea");
    await page.evaluate(() => {
        window.steps = [];
        const bar = document.querySelector("progress");
        new MutationObserver(() => window.steps.push([bar.hidden, bar.value])).observe(bar, { attributes: true });
    });
    await input.setInputFiles({ name: `${name}-large.png`, mimeType: "image/png", buffer: png(2_500_000) });
    await send.click();
    await until(async () => (await text(page, "#last")) === "Sea image/png 2500008 true", "the large file");
    assert.equal(fs.statSync(path.join(folder, `${name}-large.png`)).size, 2_500_008);
    const steps = await page.evaluate(() => window.steps);
    assert.ok(steps.some(([hidden, value]) => !hidden && value === 100) && steps.at(-1)[0], "the progress");
    assert.equal(await input.inputValue(), "");
    // Dropped anywhere on the form.
    await page.locator("form[data-drop]").evaluate((form, name) => {
        const data = new DataTransfer();
        data.items.add(new File([new Uint8Array([0x89, 0x50, 0x4e, 0x47, 13, 10, 26, 10])], name, { type: "image/png" }));
        for (const type of ["dragover", "drop"]) form.querySelector("label").dispatchEvent(new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: data }));
    }, `${name}-drop.png`);
    await page.getByLabel("Caption").fill("Drop");
    await send.click();
    await until(async () => (await text(page, "#last")) === "Drop image/png 8 true", "the dropped file");
    // Too large: said beside the input, and the text stays.
    await page.getByLabel("Caption").fill("Huge");
    await input.setInputFiles({ name: "huge.png", mimeType: "image/png", buffer: png(3_010_000) });
    await send.click();
    await until(async () => (await input.getAttribute("aria-invalid")) === "true", "the refused file");
    assert.equal(await page.getByLabel("Caption").inputValue(), "Huge");
    assert.equal(await text(page, "#last"), "Drop image/png 8 true");
    await done(page);
}

// A page with a component runs the scripts of its site. None of them may be a
// file that a visitor sent or named.
async function sent(browser) {
    const page = await open(browser, "/");
    const names = ["a.js", "a.mjs", "a.JS", "a.cjs", "a.txt", "a.json", "a.html", "a.svg", "a.xml", "a", "a.js.txt"];
    for (const name of names) fs.writeFileSync(path.join(folder, name), "window.ran = true");
    fs.writeFileSync(path.join(folder, "sent.txt"), "window.ran = true");
    const run = (source, type) => page.evaluate(async ([source, type]) => {
        const script = Object.assign(document.createElement("script"), { type, src: source });
        const end = await new Promise(done => { script.onload = script.onerror = event => done(event.type); document.head.append(script); });
        return [end, window.ran === true];
    }, [source, type]);
    // The client itself shows that this way of asking works.
    const client = await page.locator("script[src]").getAttribute("src");
    assert.deepEqual(await run(client + "?again", "module"), ["load", false]);
    for (const where of ["kept", "renamed", "made"]) {
        for (const name of names) {
            for (const type of ["", "module"]) assert.deepEqual(await run(`/${where}/${name}`, type), ["error", false], `${where} ${name} ${type}`);
        }
    }
    // Neither is text, data or a page with words of a visitor, nor a worker that would stay.
    for (const at of ["/text", "/pages/data", "/pages/quoted", "/search?query=window.ran=true"]) {
        for (const type of ["", "module"]) assert.deepEqual(await run(at, type), ["error", false], `${at} ${type}`);
    }
    assert.equal(await page.evaluate(async () => {
        const kept = navigator.serviceWorker && await navigator.serviceWorker.register("/made/a.js").then(() => true, () => false);
        const ran = await new Promise(done => {
            const worker = new Worker("/made/a.js");
            worker.onerror = () => done(false);
            worker.onmessage = () => done(true);
        });
        return Boolean(kept || ran);
    }), false);
    for (const name of [...names, "sent.txt"]) fs.rmSync(path.join(folder, name), { force: true });
    await page.context().close();
}

// The same pages with scripts off, and without the script.
async function plain(browser, scripts) {
    const page = await open(browser, "/pages/strict", { javaScriptEnabled: scripts });
    if (scripts) {
        // The policy of this page refuses the script, and each press still works.
        const alone = component(page, "lamp-1").getByRole("button");
        // The browser's own event says so. Not each browser writes it to the console.
        await page.addInitScript(() => document.addEventListener("securitypolicyviolation", event => (window.refused ??= []).push(event.blockedURI)));
        await page.reload();
        await until(() => page.evaluate(() => (window.refused ?? []).some(uri => uri.includes("/_live/"))), "the refused script");
        assert.equal(await page.evaluate(() => history.state), null);
        await loads(page, () => alone.click());
        assert.equal(await alone.textContent(), "Lamp is true");
        // The script of the other pages does not arrive.
        await page.route("**/_live/*.js", route => route.abort());
    }
    await page.goto(origin + "/");
    const first = component(page, "counter-1").getByRole("button", { name: /Count is/ });
    await loads(page, () => first.click());
    await loads(page, () => first.press("Enter"));
    assert.equal((await counts(page))[0], "Count is 2");
    await page.goto(origin + "/basket");
    await loads(page, () => page.getByRole("button", { name: 'Remove Apple & "pear"' }).click());
    assert.equal(await text(page, "#last"), 'Apple & "pear" of Bo');
    await page.goto(origin + "/search");
    await page.getByRole("searchbox").fill("che");
    await page.getByRole("combobox").selectOption("name");
    await loads(page, () => page.getByRole("searchbox").press("Enter"));
    assert.equal(await text(page, "#count"), "1 found");
    assert.equal(await text(page, "#sort"), "name false");
    await page.goto(origin + "/order");
    await page.getByRole("textbox", { name: "Title" }).fill("T");
    await loads(page, () => page.getByRole("button", { name: "Save" }).click());
    assert.equal(await page.getByRole("textbox", { name: "Title" }).getAttribute("aria-invalid"), "true");
    assert.equal(await page.getByRole("textbox", { name: "Title" }).inputValue(), "T");
    await page.getByRole("textbox", { name: "Title" }).fill("Tea");
    await page.getByRole("spinbutton", { name: "Seats" }).fill("2");
    await page.getByRole("radio", { name: "Large" }).check();
    await loads(page, () => page.getByRole("button", { name: "Save" }).click());
    assert.equal(await text(page, "#saved"), "Tea|2|null||false|large||");
    await page.context().close();
}

(async () => {
    let failed = false;
    for (const name of (process.env.BROWSERS ?? "chromium").split(",")) {
        const browser = await playwright[name].launch({ executablePath: process.env[name.toUpperCase() + "_EXECUTABLE_PATH"] });
        try {
            const cases = { presses, lists, typing, forms, files, ...parts, sent, off: () => plain(browser, false), missing: () => plain(browser, true) };
            // One run says everything that fails.
            for (const [what, run] of Object.entries(cases)) {
                if (process.env.CASES && !process.env.CASES.split(",").includes(what)) continue;
                trail.length = 0;
                await run(browser, name).catch(async error => { failed = true; console.error(`${name}, ${what}:`, error); await told(); });
            }
        } finally {
            await browser.close();
        }
        console.log(name, "finished");
    }
    if (failed) process.exit(1);
})().catch(error => {
    console.error(error);
    process.exit(1);
});
