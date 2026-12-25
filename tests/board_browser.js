// The task board as a visitor uses it, for board.py, which passes the running
// server on stdin.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const playwright = require("playwright");

const { origin } = JSON.parse(fs.readFileSync(0, "utf8"));

async function until(check, what) {
    for (let i = 0; i < 100; i++) {
        if (await check()) return;
        await new Promise(done => setTimeout(done, 50));
    }
    assert.fail(what);
}

(async () => {
    const browser = await playwright.chromium.launch({ executablePath: process.env.CHROMIUM_EXECUTABLE_PATH });
    try {
        const page = await browser.newPage();
        page.setDefaultTimeout(8000);
        const faults = [];
        page.on("pageerror", error => faults.push(String(error)));
        const button = name => page.getByRole("button", { name, exact: true });
        const list = name => page.getByRole("list", { name });
        const task = title => page.locator("li[data-item]", { hasText: title });
        const stand = (...wanted) => until(async () => {
            const found = [];
            for (const name of ["To do", "Doing", "Done"]) found.push((await list(name).locator("button[value=edit]").allTextContents()).join());
            return found.join("|") === wanted.join("|");
        }, wanted.join("|"));

        await page.goto(origin + "/");
        await page.keyboard.press("Control+k");
        // The new input has the focus, so one after another is typed.
        for (const title of ["Tea", "Bread", "Milk"]) {
            await until(() => page.evaluate(() => document.activeElement.name === "title" && document.activeElement.value === ""), "the input");
            await page.keyboard.type(title);
            await page.keyboard.press("Enter");
            await button(title).waitFor();
        }
        await page.keyboard.press("Escape");
        await until(async () => !(await page.getByLabel("New task").count()), "Escape");
        await stand("Tea,Bread,Milk", "", "");

        await task("Milk").dragTo(list("Doing"));
        await stand("Tea,Bread", "Milk", "");
        await task("Bread").focus();
        await page.keyboard.press("Alt+ArrowUp");
        await stand("Bread,Tea", "Milk", "");
        await page.keyboard.press("Alt+ArrowRight");
        await stand("Tea", "Milk,Bread", "");

        // A card saves itself, and stays open while the board changes.
        await button("Tea").click();
        await page.getByLabel("Text").fill("Green");
        await until(() => page.getByText("Not saved yet").isVisible(), "the sign");
        await until(() => page.getByText("Not saved yet").isHidden(), "the save");
        await button("Move Milk to Done").click();
        await stand("", "Bread", "Milk");
        assert.equal(await page.getByLabel("Text").inputValue(), "Green");
        await page.getByLabel("Text").press("Escape");
        await stand("Tea", "Bread", "Milk");
        const [table] = await Promise.all([page.waitForEvent("download"), button("Export").click()]);
        assert.ok(fs.readFileSync(await table.path(), "utf8").includes("Tea,Green"));

        await page.mouse.wheel(0, 100000);
        await until(async () => (await page.locator("#live-figures-1").textContent()).includes("Done: 1"), "the figures");
        await page.getByRole("link", { name: "Done" }).click();
        await until(async () => (await page.locator("h1").textContent()) === "Done", "the other page");
        await page.goBack();
        await page.getByLabel("Search").fill("mil");
        await stand("", "", "Milk");
        assert.equal(page.url(), origin + "/?query=mil");
        await page.getByLabel("Search").fill("");
        await stand("Tea", "Bread", "Milk");
        await task("Bread").dragTo(page.getByText("Drop a task here"));
        await stand("Tea", "", "Milk");
        assert.deepEqual(faults, []);

        // The same buttons without scripts.
        const plain = await (await browser.newContext({ javaScriptEnabled: false })).newPage();
        await plain.goto(origin + "/");
        // A click or a key loads another page, and a key does not wait for it.
        const loads = act => Promise.all([plain.waitForEvent("load"), act()]);
        await loads(() => plain.getByRole("button", { name: "Move Tea to Done", exact: true }).click());
        assert.deepEqual(await plain.getByRole("list", { name: "Done" }).locator("button[value=edit]").allTextContents(), ["Milk", "Tea"]);
        await loads(() => plain.getByRole("button", { name: "New task" }).click());
        await plain.getByLabel("New task").fill("Eggs");
        await loads(() => plain.getByLabel("New task").press("Enter"));
        assert.deepEqual(await plain.getByRole("list", { name: "To do" }).locator("button[value=edit]").allTextContents(), ["Eggs"]);
    } finally {
        await browser.close();
    }
})().catch(error => {
    console.error(error);
    process.exit(1);
});
