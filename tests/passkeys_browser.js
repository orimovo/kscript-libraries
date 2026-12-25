// The passkeys example in Chromium, with the test device of its own protocol.
// passkeys.py starts it with --browser.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { chromium } = require("playwright");

const { origin, host, port, password } = JSON.parse(fs.readFileSync(0, "utf8"));

(async () => {
    const browser = await chromium.launch({
        executablePath: process.env.CHROMIUM_EXECUTABLE_PATH,
        // A page without a trusted certificate has no passkeys. Without a port
        // it is a page of this computer.
        args: port ? [`--host-resolver-rules=MAP ${host}:443 127.0.0.1:${port}, MAP * ~NOTFOUND`, "--ignore-certificate-errors"] : [],
    });
    try {
        const context = await browser.newContext();
        context.setDefaultTimeout(8000);
        const page = await context.newPage();
        const problems = [];
        page.on("pageerror", error => problems.push(error.message));
        page.on("console", line => { if (/Content Security Policy/.test(line.text())) problems.push(line.text()); });
        const device = await context.newCDPSession(page);
        await device.send("WebAuthn.enable");
        const add = async (protocol = "ctap2") => (await device.send("WebAuthn.addVirtualAuthenticator", { options: {
            protocol, transport: "internal", hasResidentKey: true, hasUserVerification: true, isUserVerified: true,
        } })).authenticatorId;
        const phone = await add();
        const held = async () => (await device.send("WebAuthn.getCredentials", { authenticatorId: phone })).credentials;
        const form = action => page.locator(`form[action="${action}"]`);
        // Presses the button of a form and waits for the answer to its POST.
        const press = async (action, status = 200) => {
            const answered = page.waitForResponse(reply => reply.request().method() === "POST");
            await form(action).getByRole("button").click();
            assert.equal((await answered).status(), status);
            await page.waitForURL(origin + action);
        };
        const refused = async action => {
            await form(action).getByRole("button").click();
            await form(action).locator("[data-passkey-status]:not(:empty)").waitFor();
        };
        const address = "browser@example.test";

        await page.goto(origin + "/");
        await form("/sign-up").locator("[name=address]").fill(address);
        await press("/sign-up");
        await page.goto(origin + "/");
        assert.equal(await page.locator("#address").textContent(), address);
        const [made] = await held();
        assert.equal(made.rpId, host);
        assert.equal(made.isResidentCredential, true);
        // The device shows the address that the person typed.
        assert.equal(made.userName ?? address, address);
        // The same device does not get a second one for this account.
        await refused("/passkeys");
        assert.equal((await held()).length, 1);

        // Sign in without an address, also from a page that waited for long.
        await press("/logout");
        await page.goto(origin + "/");
        await page.evaluate(() => { const now = performance.now.bind(performance); performance.now = () => now() + 900000; });
        const again = page.waitForRequest(request => request.method() === "GET" && request.resourceType() === "fetch");
        await press("/sign-in");
        await again;
        await page.goto(origin + "/");
        assert.equal(await page.locator("#address").textContent(), address);

        // Nobody touched the device, or it is not the person.
        await press("/logout");
        await page.goto(origin + "/");
        await page.evaluate(() => addEventListener("passkeyproblem", event => {
            event.preventDefault();
            document.body.dataset.reason = event.detail.reason;
        }));
        await device.send("WebAuthn.setUserVerified", { authenticatorId: phone, isUserVerified: false });
        await form("/sign-in").getByRole("button").click();
        await page.locator("body[data-reason]").waitFor();
        assert.equal(await page.locator("body").getAttribute("data-reason"), "cancelled");
        assert.equal(await form("/sign-in").locator("[data-passkey-status]").textContent(), "");
        await device.send("WebAuthn.setUserVerified", { authenticatorId: phone, isUserVerified: true });
        await press("/sign-in");

        // An account with a password adds one, and signs in with it.
        await device.send("WebAuthn.removeVirtualAuthenticator", { authenticatorId: phone });
        const laptop = await add();
        await page.goto(origin + "/");
        await press("/logout");
        await page.goto(origin + "/");
        for (const action of ["/register", "/login"]) {
            await form(action).locator("[name=address]").fill("both@example.test");
            await form(action).locator("[name=password]").fill(password);
            await press(action);
            await page.goto(origin + "/");
        }
        await form("/passkeys").locator("[name=password]").fill(password);
        await form("/passkeys").locator("[name=name]").fill("Laptop");
        await press("/passkeys");
        await page.goto(origin + "/");
        assert.equal(await page.locator("li strong").textContent(), "Laptop");
        await press("/logout");
        await page.goto(origin + "/");
        await press("/sign-in");
        await page.goto(origin + "/");
        assert.equal(await page.locator("#address").textContent(), "both@example.test");
        const { credentials } = await device.send("WebAuthn.getCredentials", { authenticatorId: laptop });
        assert.equal(credentials.length, 1);
        assert.deepEqual(problems, []);
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
