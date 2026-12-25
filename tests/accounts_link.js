// Ask for a sign-in link and open it from another site, in Chromium.
// accounts.py starts it with --browser and writes the mailed link to a file.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { chromium } = require("playwright");

const { origin, host, port, mail, address } = JSON.parse(fs.readFileSync(0, "utf8"));

(async () => {
    const browser = await chromium.launch({
        executablePath: process.env.CHROMIUM_EXECUTABLE_PATH,
        args: [`--host-resolver-rules=MAP ${host}:443 127.0.0.1:${port}, MAP * ~NOTFOUND`],
    });
    try {
        const context = await browser.newContext({ ignoreHTTPSErrors: true });
        context.setDefaultTimeout(8000);
        const page = await context.newPage();
        await page.goto(origin + "/");
        const asked = page.locator("form[action='/mail-login']");
        await asked.locator("[name=address]").fill(address);
        await asked.getByRole("button").click();
        while (!fs.existsSync(mail)) await page.waitForTimeout(50);
        const link = fs.readFileSync(mail, "utf8");

        await context.route("https://webmail.test/", route => route.fulfill({
            contentType: "text/html", body: `<a href="${link}" target="_blank" rel="noopener">Open</a>`,
        }));
        await page.goto("https://webmail.test/");
        const opened = context.waitForEvent("page");
        await page.getByRole("link").click();
        const tab = await opened;
        // The first page has no form that posts. Its button leads to the one that has.
        await tab.getByRole("button").waitFor();
        assert.equal(await tab.locator("form[method=post]").count(), 0);
        await tab.getByRole("button").click();
        await tab.locator("form[method=post]").waitFor();
        const answered = tab.waitForResponse(response => response.request().method() === "POST");
        await tab.getByRole("button").click();
        assert.equal((await answered).status(), 200);
        await tab.goto(origin + "/");
        assert.equal(await tab.locator("#address").textContent(), address);
        assert.equal(await tab.locator("form[action='/logout']").count(), 1);

        // Signed in now: a link on another site opens the page as this person, and
        // a form there changes nothing.
        await context.route("https://news.test/", route => route.fulfill({
            contentType: "text/html", body: `<a href="${origin}/">Open</a><form method="post" action="${origin}/logout"><button>Out</button></form>`,
        }));
        const visit = async act => {
            await tab.goto("https://news.test/");
            const answer = tab.waitForResponse(response => response.url().startsWith(origin));
            await act();
            return (await answer).status();
        };
        assert.equal(await visit(() => tab.getByRole("link").click()), 200);
        assert.equal(await tab.locator("#address").textContent(), address);
        assert.notEqual(await visit(() => tab.getByRole("button").click()), 200);
        // A third site in between, a form that only asks, and a new window.
        await context.route("https://short.test/", route => route.fulfill({ status: 302, headers: { location: origin + "/" } }));
        await context.route("https://news.test/more", route => route.fulfill({
            contentType: "text/html", body: `<a href="https://short.test/">Short</a><form action="${origin}/"><button>Ask</button></form>`,
        }));
        for (const role of ["link", "button"]) {
            await tab.goto("https://news.test/more");
            const answer = tab.waitForResponse(response => response.url().startsWith(origin));
            await tab.getByRole(role).click();
            const reply = await answer;
            assert.deepEqual([reply.status(), await reply.headerValue("set-cookie")], [200, null]);
        }
        // Without a click, as a page that moves on by itself.
        assert.equal(await visit(() => tab.evaluate(where => { location.href = where; }, origin + "/")), 200);
        assert.equal(await tab.locator("#address").textContent(), address);
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
