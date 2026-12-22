// Sign up, in and out of an example that uses kscript/auth, in Chromium.
// browser_auth.py and fullstack.py start it with --browser.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { chromium } = require("playwright");

const { origin, host, port, path, password } = JSON.parse(fs.readFileSync(0, "utf8"));

(async () => {
    const browser = await chromium.launch({
        executablePath: process.env.CHROMIUM_EXECUTABLE_PATH,
        args: [`--host-resolver-rules=MAP ${host}:443 127.0.0.1:${port}, MAP * ~NOTFOUND`],
    });
    try {
        for (const javaScriptEnabled of [true, false]) {
            const context = await browser.newContext({ javaScriptEnabled, ignoreHTTPSErrors: true });
            context.setDefaultTimeout(8000);
            const page = await context.newPage();
            const address = `chromium-${javaScriptEnabled}@example.test`;

            // Presses a button of the account page and returns the status.
            const press = async (name, fields = {}) => {
                await page.goto(origin + path);
                const button = page.getByRole("button", { name, exact: true });
                const form = page.locator("form", { has: button });
                for (const [key, value] of Object.entries(fields)) await form.locator(`[name=${key}]`).fill(value);
                const answered = page.waitForResponse(response => response.request().method() === "POST");
                await button.click();
                const response = await answered;
                assert.equal((await response.request().allHeaders()).origin, origin);
                return response.status();
            };

            assert.equal(await press("Register", { address, password }), 202);
            assert.equal(await press("Sign in", { address, password }), 200);

            // Another site still cannot post here, whatever policy it picks, even
            // with the live proof. The browser also keeps the Lax cookie back, so
            // browser_auth.py covers the origin check on its own.
            await page.goto(origin + path);
            const csrf = await page.locator("[name=csrf]").first().inputValue();
            await page.route("https://elsewhere.test/*", route => route.fulfill({
                contentType: "text/html", headers: { "Referrer-Policy": new URL(route.request().url()).pathname.slice(1) },
                body: `<form method="post" action="${origin}/logout"><input type="hidden" name="csrf" value="${csrf}"><button>Go</button></form>`,
            }));
            for (const policy of ["same-origin", "no-referrer", "unsafe-url"]) {
                await page.goto("https://elsewhere.test/" + policy);
                const answered = page.waitForResponse(response => response.request().method() === "POST");
                await page.getByRole("button").click();
                assert.equal((await answered).status(), 403);
            }
            // Still signed in, so none of those posts did anything.
            assert.equal(await press("Sign out"), 200);
            await context.close();
        }
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
