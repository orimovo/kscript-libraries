// kscript/auth passkeys. The form is an ordinary one: this script asks the
// browser for the passkey, puts its answer in the hidden field `answer` and
// sends the form. The provider checks the answer, so nothing here is trusted.
//
//   <form method="post" action="/passkey">
//     <input type="hidden" data-passkey value="{{@options}}">
//     <input type="hidden" name="csrf" value="...">
//     <input type="hidden" name="answer">
//     <button>Sign in with a passkey</button>
//     <p role="status" data-passkey-status></p>
//   </form>
//
// For words of your own, listen for `passkeyproblem` and call preventDefault().
// `event.detail.reason` is one of the keys below.
const WORDS = {
    unsupported: "This browser has no passkeys here. Use another way to sign in.",
    cancelled: "Nothing was sent. Press the button to try again.",
    exists: "This device already has a passkey for your account.",
    old: "This page is too old. Reload it and try again.",
    failed: "That did not work. Reload the page and try again.",
};
const loaded = performance.now();
const busy = new WeakSet();

const bytes = text => Uint8Array.from(atob(text.replace(/-/g, "+").replace(/_/g, "/")), c => c.charCodeAt(0));
const text = buffer => btoa(Array.from(new Uint8Array(buffer), b => String.fromCharCode(b)).join(""))
    .replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const field = (form, name) => form.querySelector(`[name="${name}"]`)?.value ?? "";
// The options are in a field without a name, which a form does not send.
const asks = form => form.querySelector("input[data-passkey]")?.value ?? "";
const listed = list => (list ?? []).map(one => ({ ...one, id: bytes(one.id) }));

function say(form, reason) {
    const problem = new CustomEvent("passkeyproblem", { bubbles: true, cancelable: true, detail: { reason } });
    if (!form.dispatchEvent(problem)) return;
    let line = form.querySelector("[data-passkey-status]");
    if (!line) {
        line = document.createElement("p");
        line.setAttribute("role", "status");
        line.setAttribute("data-passkey-status", "");
        form.append(line);
    }
    line.textContent = WORDS[reason];
}

// A challenge lives for five minutes. A sign-in page often waits for longer,
// so ask the same page for a new one.
async function options(form) {
    const given = JSON.parse(asks(form));
    const { timeout } = given.create ?? given.get;
    if (performance.now() - loaded < timeout - 60000) return given;
    const reply = await fetch(location.href, { headers: { Accept: "text/html" }, redirect: "error" });
    const page = new DOMParser().parseFromString(await reply.text(), "text/html");
    const action = form.getAttribute("action");
    const found = [...page.querySelectorAll("form")].find(one => asks(one) && one.getAttribute("action") === action);
    // Another session has another proof, and what was typed here is not its.
    if (!found || field(found, "csrf") !== field(form, "csrf")) throw new DOMException("", "OldPage");
    return JSON.parse(asks(found));
}

async function ask(form) {
    const given = await options(form);
    if (given.get) {
        const publicKey = { ...given.get, challenge: bytes(given.get.challenge), allowCredentials: listed(given.get.allowCredentials) };
        const made = await navigator.credentials.get({ publicKey });
        return {
            id: made.id,
            clientDataJSON: text(made.response.clientDataJSON),
            authenticatorData: text(made.response.authenticatorData),
            signature: text(made.response.signature),
            userHandle: made.response.userHandle ? text(made.response.userHandle) : null,
        };
    }
    const { create } = given;
    // Somebody who signs up has typed the address into this form.
    const name = create.user.name || field(form, "address");
    const user = { id: bytes(create.user.id), name, displayName: create.user.displayName || field(form, "name") || name };
    const publicKey = { ...create, user, challenge: bytes(create.challenge), excludeCredentials: listed(create.excludeCredentials) };
    const made = await navigator.credentials.create({ publicKey });
    return {
        id: made.id,
        clientDataJSON: text(made.response.clientDataJSON),
        attestationObject: text(made.response.attestationObject),
    };
}

const reasons = { NotAllowedError: "cancelled", AbortError: "cancelled", InvalidStateError: "exists", NotSupportedError: "unsupported", OldPage: "old" };

addEventListener("submit", async event => {
    const form = event.target;
    // Without options the server says what is missing.
    if (!asks(form) || event.defaultPrevented) return;
    event.preventDefault();
    if (busy.has(form)) return;
    if (!window.PublicKeyCredential || !navigator.credentials) return say(form, "unsupported");
    busy.add(form);
    try {
        const answer = form.querySelector('[name="answer"]');
        answer.value = JSON.stringify(await ask(form));
        // The browser has checked the fields already. This sends no event.
        HTMLFormElement.prototype.submit.call(form);
    } catch (problem) {
        say(form, reasons[problem?.name] ?? "failed");
    } finally {
        busy.delete(form);
    }
});
// The answer works once, so a page from the back button starts again.
addEventListener("pageshow", event => {
    if (event.persisted && document.querySelector("input[data-passkey]")) location.reload();
});
