// The browser cases of the components in tests/fixtures/live/parts.kscript, for
// live_browser.js. Everything is done with a mouse or a keyboard.
const assert = require("node:assert/strict");
const fs = require("node:fs");

module.exports = ({ origin, open, done, until, loads, text, component, focused, LIVE }) => {
    const button = (page, name) => page.getByRole("button", { name, exact: true });
    const is = (page, selector, value) => until(async () => (await text(page, selector)) === value, `${selector} is ${value}`);
    const all = (page, selector) => page.locator(selector).allTextContents();

    async function nested(browser) {
        const page = await open(browser, "/nested");
        await button(page, "Row 1 is 0").click();
        await button(page, "Five for 1").click();
        await is(page, "#total-a", "6");
        assert.equal(await text(page, "#total-b"), "0");
        assert.equal(await text(page, "#tally"), "6");
        // A row that moves stays the same element, with its count and its focus.
        const row = button(page, "Row 1 is 6");
        await row.evaluate(node => { window.row = node; });
        await button(page, "Turn a").click();
        await until(async () => (await all(page, "#live-rows-1 li"))[1].includes("Row 1 is 6"), "the order");
        assert.ok(await row.evaluate(node => window.row === node));
        await row.press("Enter");
        await is(page, "#total-a", "7");
        assert.ok(await focused(button(page, "Row 1 is 7")));
        // Only what changed goes along, with those around it.
        const sent = new URLSearchParams(page.posts.at(-1).postData());
        assert.equal([...sent.keys()].filter(name => name.startsWith("_seal")).length, 3);
        // A refusal is said once, in the words of the page.
        await button(page, "Refuse 2").click();
        await until(() => page.locator("[data-show=changed]:visible").count(), "the refusal");
        assert.equal(await page.locator("[data-show]:visible").count(), 1);
        await done(page);
    }

    async function events(browser) {
        const page = await open(browser, "/keys");
        await is(page, "#last", "loaded");
        const field = page.getByRole("textbox", { name: "Field" });
        await field.click();
        await page.keyboard.type("tea", { delay: 30 });
        await is(page, "#last", "typed tea");
        assert.equal(page.posts.length, 2);
        await page.keyboard.press("Enter");
        await is(page, "#last", "key Enter");
        await page.keyboard.press("Escape");
        await is(page, "#last", "escape");
        assert.equal(await field.inputValue(), "tea");
        // A key for the whole page, but not while somebody types.
        await page.keyboard.press("Control+k");
        await is(page, "#last", "palette");
        await page.keyboard.type("j");
        await is(page, "#last", "typed teaj");
        await page.getByRole("combobox").selectOption("two");
        await is(page, "#last", "typed two");
        // Leaving the box means leaving all of it.
        const before = page.posts.length;
        await page.getByRole("textbox", { name: "First" }).click();
        await is(page, "#last", "in");
        await page.keyboard.press("Tab");
        await page.waitForTimeout(200);
        assert.equal(page.posts.length, before + 1);
        await button(page, "Once").click();
        await is(page, "#last", "once");
        await button(page, "Limited").click();
        await is(page, "#last", "limited");
        const times = await text(page, "#times");
        await button(page, "Once").click();
        await button(page, "Limited").click();
        await page.waitForTimeout(300);
        assert.equal(await text(page, "#times"), times);
        await page.keyboard.press("j");
        await is(page, "#last", "next");
        await page.locator("#pad").click({ position: { x: 4, y: 5 } });
        await is(page, "#last", "at point");
        await page.locator("#pad").dblclick();
        await is(page, "#last", "double");
        await page.evaluate(() => document.querySelector("dialog").showModal());
        await page.keyboard.press("Escape");
        await is(page, "#last", "closed");
        // Not for something inside it, and when a button is let go.
        const sent = page.posts.length;
        await page.locator("#inner").dblclick();
        await page.waitForTimeout(200);
        assert.equal(page.posts.length, sent);
        await page.locator("#own").dblclick({ position: { x: 300, y: 5 } });
        await is(page, "#last", "own");
        await page.locator("#lift").click();
        await is(page, "#last", "released");
        await done(page);
    }

    // What a component draws over the page stays open, and a tall text field
    // stays tall, while it is drawn again. A script of the site hears each press.
    async function overlays(browser) {
        const page = await open(browser, "/keys");
        await is(page, "#last", "loaded");
        await page.evaluate(() => {
            window.heard = [];
            for (const type of ["live:send", "live:drawn"]) document.addEventListener(type, event => window.heard.push([type, event.detail.call, event.detail.status ?? null]));
        });
        const grows = page.getByRole("textbox", { name: "Grows" });
        const height = field => field.evaluate(node => node.offsetHeight);
        const low = await height(grows);
        await grows.fill("1\n2\n3\n4\n5\n6\n7\n8");
        const stays = page.getByRole("textbox", { name: "Stays" });
        await stays.fill("1\n2\n3\n4\n5\n6\n7\n8");
        const tall = await height(grows);
        assert.ok(tall > low * 2, `${low} then ${tall}`);
        assert.equal(await height(stays), low);
        await button(page, "Tip").click();
        await button(page, "Again").click();
        await is(page, "#last", "tip");
        assert.ok(await page.locator("#tip").isVisible());
        assert.equal(await height(grows), tall);
        const call = 'say {"what":"tip"}';
        assert.deepEqual(await page.evaluate(() => window.heard), [["live:send", call, null], ["live:drawn", call, 200]]);
        await grows.fill("");
        assert.equal(await height(grows), low);
        // Neither the page nor a box around a tall field moves: not while it is
        // typed in, and not when the component is drawn again.
        await page.setViewportSize({ width: 800, height: 400 });
        const long = "line\n".repeat(30);
        await grows.fill(long);
        const inside = page.getByRole("textbox", { name: "Inside" });
        await inside.fill(long);
        const where = () => page.evaluate(() => [scrollY, document.querySelector("#panel").scrollTop]);
        await page.evaluate(() => {
            // Not a style of the element, which the next answer would take away.
            const sheet = new CSSStyleSheet();
            sheet.replaceSync("#panel { height: 100px; overflow: auto }");
            document.adoptedStyleSheets = [sheet];
            document.querySelector("#panel").scrollTop = 150;
            scrollTo(0, document.documentElement.scrollHeight);
        });
        const at = await where();
        assert.ok(at[0] > 100 && at[1] === 150, `scrolled ${at}`);
        for (const field of [grows, inside]) await field.evaluate(node => node.dispatchEvent(new Event("input", { bubbles: true })));
        assert.deepEqual(await where(), at);
        const times = await text(page, "#times");
        await button(page, "Again").evaluate(node => node.click());
        await until(async () => (await text(page, "#times")) !== times, "the answer");
        assert.deepEqual(await where(), at);
        // A check of one input is no press, and no script hears of one.
        const [heard, posts] = [await page.evaluate(() => window.heard.length), page.posts.length];
        await page.getByRole("textbox", { name: "Nick" }).fill("Ann");
        await page.getByRole("textbox", { name: "Nick" }).blur();
        await until(() => page.posts.length > posts, "the check");
        await page.waitForTimeout(300);
        assert.equal(await page.evaluate(() => window.heard.length), heard);
        await done(page);
    }

    async function clock(browser) {
        const page = await open(browser, "/clock");
        await page.getByRole("textbox").click();
        await page.keyboard.type("half a wo");
        await is(page, "#ticks", "2");
        // What is typed and the focus stay, and nothing says busy.
        assert.equal(await page.getByRole("textbox").inputValue(), "half a wo");
        assert.ok(await focused(page.getByRole("textbox")));
        // Without a connection it rests, and goes on after.
        await page.context().setOffline(true);
        await page.waitForTimeout(300);
        const rested = page.posts.length;
        await page.waitForTimeout(1500);
        assert.equal(page.posts.length, rested);
        await page.context().setOffline(false);
        await is(page, "#ticks", "4");
        await button(page, "Stop").click();
        await until(async () => !(await page.getByText("Running").count()), "the stop");
        const stopped = page.posts.length;
        await page.waitForTimeout(1300);
        assert.equal(page.posts.length, stopped);
        await done(page);
    }

    async function views(browser) {
        const page = await open(browser, "/endless", { viewport: { width: 600, height: 300 } });
        await page.waitForTimeout(300);
        assert.equal(await text(page, "#end"), "20");
        await page.mouse.move(100, 100);
        // Firefox scrolls to where the page ended before, so go on, as a person does.
        await until(async () => { await page.mouse.wheel(0, 100000); return (await text(page, "#end")) === "60"; }, "the end");
        // There is no more, so it stops asking.
        await page.mouse.wheel(0, 100000);
        await page.waitForTimeout(500);
        const sent = page.posts.length;
        await page.waitForTimeout(500);
        assert.equal(page.posts.length, sent);
        await page.goto(origin + "/lazy");
        await is(page, "#sales", "Sales of 2026");
        await button(page, "Seen 0").click();
        await button(page, "Seen 1").waitFor();
        await done(page);
    }

    async function dragging(browser) {
        const page = await open(browser, "/board");
        const card = n => page.locator("li", { hasText: `Card ${n}` });
        const stand = async (left, right) => until(async () => (await all(page, "#left li")).join() === left.map(n => `Card ${n}`).join()
            && (await all(page, "#right li")).join() === right.map(n => `Card ${n}`).join(), `${left} and ${right}`);
        const half = async (n, part) => { const box = await card(n).boundingBox(); return { x: 40, y: box.height * part }; };
        await page.waitForFunction(() => performance.getEntriesByType("resource").some(entry => entry.name.includes("/_live/more.")));
        await card(3).dragTo(card(1), { targetPosition: await half(1, 0.2) });
        await stand([3, 1, 2], [4]);
        await card(3).dragTo(card(4), { targetPosition: await half(4, 0.8) });
        await stand([1, 2], [4, 3]);
        await card(4).dragTo(page.locator("#bin"));
        await stand([1, 2], [3]);
        await card(1).dragTo(page.locator("#spot"));
        await is(page, "#spot", "1 inside");
        assert.equal(await page.locator("[data-over],[data-before],[data-after],[data-dragging]").count(), 0);
        // The keyboard does the same, and the card keeps the focus.
        await card(1).focus();
        await page.keyboard.press("Alt+ArrowDown");
        await stand([2, 1], [3]);
        assert.ok(await focused(card(1)));
        assert.equal(await page.locator("body>p[role=status]").textContent(), "2 / 2");
        await page.keyboard.press("Alt+ArrowRight");
        await stand([2], [3, 1]);
        assert.ok(await focused(card(1)));
        await page.keyboard.press("Alt+ArrowUp");
        await stand([2], [1, 3]);
        // At the end of its list it stays.
        const sent = page.posts.length;
        await page.keyboard.press("Alt+ArrowUp");
        await page.waitForTimeout(200);
        assert.equal(page.posts.length, sent);
        await done(page);
    }

    async function signs(browser) {
        const page = await open(browser, "/note");
        const field = page.getByRole("textbox", { name: "Text" });
        await field.click();
        await page.route(LIVE, async route => { await new Promise(end => setTimeout(end, 300)); await route.fallback(); });
        await page.keyboard.type("tea");
        await until(() => page.locator("#unsent").isVisible(), "the sign of unsent text");
        await is(page, "#saved", "1 tea");
        await until(() => page.locator("#unsent").isHidden(), "the end of that sign");
        assert.ok(await focused(field));
        // The pressed button says that it is busy, and only it.
        await field.fill("milk");
        await button(page, "Save").click();
        await until(async () => (await button(page, "Save").getAttribute("aria-busy")) === "true", "the busy button");
        await is(page, "#saved", "2 milk");
        await until(async () => (await button(page, "Save").getAttribute("aria-busy")) === null, "the end of busy");
        await page.unroute(LIVE);
        await page.context().setOffline(true);
        await until(() => page.locator("#offline").isVisible(), "the sign without a connection");
        // The author's words are shown, not those of the library too.
        await button(page, "Save").click();
        await until(() => page.locator("#lost").isVisible(), "the lost press");
        assert.equal(await page.locator("[data-own]:visible").count(), 0);
        await page.context().setOffline(false);
        await until(() => page.locator("#offline").isHidden(), "the connection");
        // What is wrong is said beside the input, without taking the focus.
        await field.click();
        await page.keyboard.type(" and far too much of it");
        await until(async () => (await field.getAttribute("aria-invalid")) === "true", "the problem");
        assert.ok(await focused(field));
        await done(page);
    }

    // WebKit may wrap plain text in a styled <pre>. Only account for
    // that exact diagnostic after proving the response has no markup.
    async function webkitText(page, response, url, type, policy, content) {
        assert.equal(response.url(), url);
        const headers = response.headers();
        assert.equal(headers["content-type"], type);
        assert.equal(headers["content-security-policy"], policy);
        assert.equal(headers["x-content-type-options"], "nosniff");
        assert.deepEqual(await response.body(), Buffer.from(content));
        if (page.faults.length) {
            const { message, page: faultUrl, source } = page.faults[0];
            assert.equal(faultUrl, url);
            assert.equal(source.url, url);
            assert.equal(source.line, 0);
            assert.equal(source.column, 0);
            assert.equal(message, "Refused to apply a stylesheet because its hash, its nonce, or 'unsafe-inline' appears in neither the style-src directive nor the default-src directive of the Content Security Policy.");
            page.faults.shift();
        }
    }

    // Playwright's WebKit does not tell of a file that a script leads to. Safari saves it.
    const saves = (page, name) => {
        page.led = 0;
        const file = request => request.url() === origin + "/file" && request.isNavigationRequest();
        page.on("request", request => { if (file(request)) page.led++; });
        if (name !== "webkit") return page.waitForEvent("download").then(item => assert.equal(item.suggestedFilename(), "sales.csv"));
        // The handoff to a download cancels WebKit's provisional navigation.
        // Starting the next load on the request alone can strand that load.
        let handed;
        const settled = request => { if (file(request)) handed = request; };
        page.on("requestfailed", settled);
        page.on("requestfinished", settled);
        return until(() => handed, "the handoff to the file").then(async () => {
            if (handed.failure() || page.url() !== origin + "/file") return;
            // WebKit on Linux sometimes displays the CSV in a generated
            // styled <pre>. Prove the attachment contains no markup and
            // that its sandbox blocked exactly that browser-added style.
            const response = await handed.response();
            assert.equal(response.status(), 200);
            const headers = response.headers();
            assert.equal(headers["content-disposition"], 'attachment; filename="sales.csv"');
            await webkitText(page, response, origin + "/file", "text/csv; charset=utf-8", "default-src 'none'; sandbox", "tea,2\n");
        });
    };

    // WebKit may still be on its way to that file, which stops the first try. The
    // client leads there once: a second time would be its fault.
    async function leave(page, name, at) {
        for (let left = 3; name === "webkit" && left; left--) {
            const stopped = await page.goto(origin + at).then(() => null, error => error);
            if (!stopped) break;
            if (left === 1 || !/interrupted by another navigation to .*\/file"/.test(stopped.message)) throw stopped;
        }
        await page.waitForTimeout(300);
        assert.equal(page.led, 1);
    }

    async function going(browser, name) {
        const page = await open(browser, "/going");
        const [given] = await Promise.all([page.waitForEvent("download"), button(page, "Give").click()]);
        assert.equal(fs.readFileSync(await given.path(), "utf8"), "tea,1\n");
        await Promise.all([saves(page, name), button(page, "Fetch").click()]);
        await leave(page, name, "/going");
        // A new input that asks for the focus has it, and what is kept stays.
        await button(page, "Edit").click();
        await is(page, "#count", "1");
        assert.ok(await focused(page.getByRole("textbox", { name: "Name" })));
        assert.equal(await text(page, "#kept"), "0");
        await button(page, "Leave").click();
        await page.waitForURL(origin + "/order");
        await done(page);
    }

    async function links(browser, name) {
        const page = await open(browser, "/one");
        await page.waitForFunction(() => performance.getEntriesByType("resource").some(entry => entry.name.includes("/_live/more.")));
        await page.evaluate(() => { window.stays = true; document.querySelector("#player").textContent = "Playing"; });
        const stays = () => page.evaluate(() => window.stays === true && document.querySelector("#player").textContent === "Playing");
        await button(page, "Row 1 is 0").click();
        await button(page, "Row 1 is 1").waitFor();
        await page.getByRole("link", { name: "Two" }).press("Enter");
        await is(page, "h1", "Two");
        assert.equal(page.url(), origin + "/two?page=2");
        assert.ok(await stays());
        assert.ok(await focused(page.locator("h1")));
        // Back: the page as it was, with what was counted there.
        await page.goBack();
        await button(page, "Row 1 is 1").waitFor();
        assert.equal(page.url(), origin + "/one");
        assert.ok(await stays());
        await button(page, "Row 1 is 1").click();
        await button(page, "Row 1 is 2").waitFor();
        // A file is a download, a page of another layout a full load.
        await Promise.all([saves(page, name), page.getByRole("link", { name: "File" }).click()]);
        await leave(page, name, "/one");
        // So is one with a script of its own.
        await page.getByRole("link", { name: "Scripted" }).click();
        await is(page, "h1", "Scripted");
        assert.equal(await page.evaluate(() => window.stays), undefined);
        await page.goto(origin + "/one");
        await page.evaluate(() => { window.stays = true; });
        await page.getByRole("link", { name: "Order" }).click();
        await is(page, "h1", "Order");
        assert.equal(await page.evaluate(() => window.stays), undefined);
        await done(page);
    }

    // Without scripts each button is a form of its own.
    async function still(browser) {
        const page = await open(browser, "/nested", { javaScriptEnabled: false });
        await loads(page, () => button(page, "Five for 1").click());
        assert.equal(await text(page, "#tally"), "5");
        await loads(page, () => button(page, "Row 1 is 5").press("Enter"));
        assert.equal(await text(page, "#total-a"), "6");
        await page.goto(origin + "/lazy");
        await loads(page, () => button(page, "Loading sales").click());
        assert.equal(await text(page, "#sales"), "Sales of 2026");
        await page.goto(origin + "/note");
        await page.getByRole("textbox", { name: "Text" }).fill("tea");
        await loads(page, () => button(page, "Save").click());
        assert.equal(await text(page, "#saved"), "1 tea");
        await page.goto(origin + "/going");
        await loads(page, () => button(page, "Leave").click());
        assert.equal(page.url(), origin + "/order");
        await page.context().close();
    }

    // What failed, or changes nothing in the page, is asked for once.
    async function repeating(browser) {
        for (const [kind, posts] of [["seen", 1], ["fails", 2], ["later", 1]]) {
            const page = await open(browser, "/repeating/" + kind);
            await until(() => page.posts.length >= posts, "the first press");
            await page.waitForTimeout(700);
            assert.equal(page.posts.length, posts, kind);
            await done(page);
        }
    }

    // A key is for what has the focus first.
    async function keys(browser) {
        const page = await open(browser, "/keys");
        await is(page, "#last", "loaded");
        const cell = page.getByRole("textbox", { name: "Cell" });
        await cell.fill("abc");
        // Home scrolls the document in macOS Firefox and leaves the caret at the end.
        await cell.press(process.platform === "darwin" ? "Meta+ArrowLeft" : "Home");
        assert.equal(await cell.evaluate(input => input.selectionStart), 0);
        await page.keyboard.press("Delete");
        assert.equal(await cell.inputValue(), "bc");
        await page.keyboard.press("Enter");
        await page.waitForTimeout(200);
        assert.equal(await text(page, "#last"), "loaded");
        await button(page, "Choose").press("Enter");
        await is(page, "#last", "chosen");
        await button(page, "Choose").press("Delete");
        await is(page, "#last", "deleted");
        await page.locator("#row").press("Enter");
        await is(page, "#last", "entered");
        // A key that is held down waits for its answers.
        await page.route(LIVE, async route => { await new Promise(end => setTimeout(end, 100)); await route.fallback(); });
        await page.locator("#row").focus();
        const before = page.posts.length;
        for (let i = 0; i < 40; i++) await page.keyboard.down("j");
        await page.keyboard.up("j");
        await is(page, "#last", "next");
        await page.waitForTimeout(300);
        assert.ok(page.posts.length - before < 20, String(page.posts.length - before));
        assert.equal(await page.locator("[data-show]:visible").count(), 0);
        await page.unroute(LIVE);
        // The place counts what is scrolled away.
        await page.evaluate(() => {
            const box = document.querySelector("#scroll");
            Object.assign(box.style, { height: "50px", overflow: "auto" });
            box.firstElementChild.style.height = "2000px";
            box.scrollTop = 900;
        });
        await page.locator("#scroll").click({ position: { x: 5, y: 5 } });
        await is(page, "#last", "deep");
        await done(page);
    }

    // What the client does with the focus and the pointer is no event of a person.
    async function pointers(browser) {
        const page = await open(browser, "/turning");
        await page.locator("#turn-b").focus();
        await until(async () => (await page.locator("li input").first().getAttribute("id")) === "turn-b", "the new place");
        await page.waitForTimeout(300);
        assert.equal(page.posts.length, 1);
        assert.ok(await focused(page.locator("#turn-b")));
        // A menu may take the end of a right click.
        await page.goto(origin + "/search");
        await page.locator("h1").hover();
        await page.mouse.down({ button: "right" });
        await page.getByRole("searchbox", { name: "Search" }).focus();
        await page.keyboard.type("bre");
        await is(page, "#count", "1 found");
        await done(page);
    }

    // The record is gone, so the page is too.
    async function gone(browser, name) {
        const id = { chromium: 900, firefox: 910, webkit: 920 }[name] + (await browser.version()).length * 1000 + Math.floor(Math.random() * 1e6);
        const page = await open(browser, "/reader/" + id);
        await button(page, "Erase").click();
        await page.waitForURL(origin + "/order");
        const url = origin + "/reader/" + (id + 1);
        await page.goto(url);
        const loaded = page.waitForResponse(response => {
            const request = response.request();
            if (response.url() !== url || request.method() !== "GET" ||
                !request.isNavigationRequest() || request.frame() !== page.mainFrame()) return false;
            // Both documents have the same URL. No fault from the live
            // document can count as a style added to the plain 404.
            assert.deepEqual(page.faults, []);
            return true;
        });
        const [response] = await Promise.all([loaded, button(page, "Only").click()]);
        assert.equal(response.status(), 404);
        if (name === "webkit") {
            await webkitText(page, response, url, "text/plain; charset=utf-8", "default-src 'none'", "404 Not Found");
        }
        assert.equal(page.posts.length, 2);
        await done(page);
    }

    // Another page of the same kind by a link is a page of its own.
    async function items(browser, name) {
        const page = await open(browser, "/item/1");
        await is(page, "#visit", "Item 1, 1 loads");
        await page.waitForFunction(() => performance.getEntriesByType("resource").some(entry => entry.name.includes("/_live/more.")));
        await page.getByRole("link", { name: "Second" }).click();
        await is(page, "#visit", "Item 2, 1 loads");
        // A press belongs to the page that it was made on, also if the person
        // has gone back since.
        await page.route(LIVE, async route => { await new Promise(end => setTimeout(end, 400)); await route.fallback(); });
        await page.getByRole("textbox", { name: "Filter" }).fill("tea");
        await page.waitForTimeout(150);
        await button(page, "Mark").click();
        await page.goBack();
        await is(page, "#visit", "Item 1, 1 loads");
        assert.ok(page.posts.slice(2, 4).every(post => new URL(post.url()).pathname === "/item/2"), page.posts.map(post => post.url()).join());
        assert.equal(page.url(), origin + "/item/1");
        await page.unroute(LIVE);
        // A button of the page that somebody leaves presses nothing on the next.
        await page.route(/\/item\/2$/, async route => { await new Promise(end => setTimeout(end, 300)); await route.fallback(); });
        await page.getByRole("link", { name: "Second" }).click();
        await button(page, "Touch").click();
        await is(page, "#visit", "Item 2, 1 loads");
        await page.waitForTimeout(200);
        assert.equal(await text(page, "#note"), "");
        // The browser asks once for a file that a link gives.
        if (name !== "webkit") {
            const asked = [];
            page.on("request", request => { if (request.url().endsWith("/file")) asked.push(request); });
            await Promise.all([page.waitForEvent("download"), page.getByRole("link", { name: "Get" }).click()]);
            assert.ok(asked.length < 2);
        }
        await done(page);
    }

    // A timer whose page has moved on says nothing to a person who did nothing.
    async function moving(browser) {
        const page = await open(browser, "/moving");
        let now = 0;
        await page.route(LIVE, route => route.continue({ headers: { ...route.request().headers(), "x-now": String(++now) } }));
        await until(async () => {
            assert.equal(await page.locator("[data-show=changed]:visible").count(), 0);
            return page.posts.length > 2;
        }, "the clock");
        await done(page);
    }

    // A form that saves itself leaves the space that somebody has just typed.
    async function spaces(browser) {
        const page = await open(browser, "/note");
        await page.getByRole("textbox", { name: "Text" }).click();
        await page.keyboard.type("green ");
        await is(page, "#saved", "1 green");
        await until(() => page.locator("#unsent").isHidden(), "the end of the sign");
        await page.keyboard.type("tea");
        await is(page, "#saved", "2 green tea");
        await done(page);
    }

    return { nested, events, overlays, repeating, keys, pointers, gone, items, moving, spaces, clock, views, dragging, signs, going, links, still };
};
