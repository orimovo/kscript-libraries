// The browser cases of issues_web.py: close an issue with scripts on and off.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const http = require("node:http");
const { DatabaseSync } = require("node:sqlite");
const { chromium } = require("playwright");

const { origin, host, port, backend, store, password } = JSON.parse(fs.readFileSync(0, "utf8"));
const db = new DatabaseSync(store, { timeout: 5000 });
const issue = () => ({ ...db.prepare("SELECT closed, revision FROM issues WHERE team = 7").get(), sent: db.prepare("SELECT count(*) AS n FROM outbox").get().n });
const reopen = () => { db.exec("UPDATE issues SET closed = 0, revision = 12, change = ''; DELETE FROM outbox"); };

// Delivers a request behind the TLS front and ignores the answer.
const deliver = async request => {
    const headers = { ...await request.allHeaders(), host };
    await new Promise((resolve, reject) => http.request(
        { host: "127.0.0.1", port: backend, path: new URL(request.url()).pathname + new URL(request.url()).search, method: "POST", headers },
        reply => reply.resume().on("end", resolve)).on("error", reject).end(request.postData()));
};

(async () => {
    const browser = await chromium.launch({
        executablePath: process.env.CHROMIUM_EXECUTABLE_PATH,
        args: [`--host-resolver-rules=MAP ${host}:443 127.0.0.1:${port}, MAP * ~NOTFOUND`],
    });
    try {
        for (const javaScriptEnabled of [true, false]) {
            reopen();
            const context = await browser.newContext({ javaScriptEnabled, ignoreHTTPSErrors: true });
            context.setDefaultTimeout(5000);
            const page = await context.newPage();
            const faults = [];
            let posts = 0;
            page.on("pageerror", error => faults.push(String(error)));
            page.on("console", message => { if (/Content Security Policy/i.test(message.text())) faults.push(message.text()); });
            await page.goto(origin + "/login");
            await page.getByLabel("Email").fill("editor@example.test");
            await page.getByLabel("Password").fill(password);
            await page.getByRole("button", { name: "Sign in" }).click();
            await page.getByRole("button", { name: "Sign out" }).waitFor();
            page.on("request", request => { if (request.method() === "POST") posts++; });
            const close = page.getByRole("button", { name: "Close issue" });
            const card = page.locator("#live-issuecard-1");
            const closed = card.getByText("Closed", { exact: true });

            // Close it, with a double click where the page stays.
            await page.goto(origin + "/cards/7");
            if (javaScriptEnabled) await close.dblclick();
            else await close.click();
            await closed.waitFor();
            assert.equal(new URL(page.url()).pathname, "/cards/7");
            if (javaScriptEnabled) assert.equal(new URL(page.url()).search, "");
            assert.deepEqual([posts, issue()], [1, { closed: 1, revision: 13, sent: 1 }]);
            // The button is gone, so the focus moves to the card, not the page.
            if (javaScriptEnabled) assert.ok(await card.evaluate(node => node === document.activeElement));
            // Without the script a reload sends the press again, and it is refused.
            await page.reload();
            assert.deepEqual([posts, issue().sent], [javaScriptEnabled ? 1 : 2, 1]);

            // Someone else closed it first. The page shows that and writes nothing.
            reopen();
            await page.goto(origin + "/cards/7");
            db.exec("UPDATE issues SET closed = 1, revision = 13");
            await close.click();
            await closed.waitFor();
            assert.deepEqual(issue(), { closed: 1, revision: 13, sent: 0 });
            await page.getByRole("alert").waitFor();

            // The answer is lost after the save. The page says so, repeats nothing
            // and shows what is saved when it is asked again.
            reopen();
            await page.goto(origin + "/cards/7");
            posts = 0;
            await page.route(/_live=/, async (route, request) => { await deliver(request); await route.abort(); });
            await close.click();
            if (javaScriptEnabled) await page.getByRole("alert").waitFor();
            else await page.waitForTimeout(500);
            await page.goto(origin + "/cards/7");
            await closed.waitFor();
            assert.deepEqual([posts, issue()], [1, { closed: 1, revision: 13, sent: 1 }]);
            assert.deepEqual(faults, []);
            await context.close();
        }
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
