// The browser cases of the components in tests/fixtures/live/parts.kscript, for
// live_browser.js. Everything is done with a mouse or a keyboard.
const assert = require("node:assert/strict");
const fs = require("node:fs");

module.exports = ({ origin, open, done, until, text, component, focused, LIVE }) => {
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

    // Playwright's WebKit does not tell of a file that a script leads to. Safari saves it.
    const saves = (page, name) => name === "webkit"
        ? page.waitForRequest(request => request.url().endsWith("/file") && request.isNavigationRequest())
        : page.waitForEvent("download").then(file => assert.equal(file.suggestedFilename(), "sales.csv"));

    async function going(browser, name) {
        const page = await open(browser, "/going");
        const [given] = await Promise.all([page.waitForEvent("download"), button(page, "Give").click()]);
        assert.equal(fs.readFileSync(await given.path(), "utf8"), "tea,1\n");
        await Promise.all([saves(page, name), button(page, "Fetch").click()]);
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
        await page.getByRole("link", { name: "Order" }).click();
        await is(page, "h1", "Order");
        assert.equal(await page.evaluate(() => window.stays), undefined);
        await done(page);
    }

    // Without scripts each button is a form of its own.
    async function still(browser) {
        const page = await open(browser, "/nested", { javaScriptEnabled: false });
        await button(page, "Five for 1").click();
        assert.equal(await text(page, "#tally"), "5");
        await button(page, "Row 1 is 5").press("Enter");
        await is(page, "#total-a", "6");
        await page.goto(origin + "/lazy");
        await button(page, "Loading sales").click();
        assert.equal(await text(page, "#sales"), "Sales of 2026");
        await page.goto(origin + "/note");
        await page.getByRole("textbox", { name: "Text" }).fill("tea");
        await button(page, "Save").click();
        assert.equal(await text(page, "#saved"), "1 tea");
        await page.goto(origin + "/going");
        await button(page, "Leave").click();
        assert.equal(page.url(), origin + "/order");
        await page.context().close();
    }

    return { nested, events, clock, views, dragging, signs, going, links, still };
};
