# KScript Highlighter for Chrome

From the libraries checkout with Python 3 and a developer catalogue containing Chrome, run:

~~~sh
tools/kscript-library chrome extension
~~~

This downloads the ZIP pinned by the installed catalogue and verifies its size and SHA-256 before writing a new folder at `~/kscript-chrome`. Choose an unused folder with `--output` for another version. Select that folder in step 2. The companion command does not change your Chrome profile.

1. For manual installation, unzip `kscript-chrome.zip` from the **library-chrome** CI artifact, or use the [extension](extension) directory directly.
2. Open `chrome://extensions`, enable **Developer mode**, select **Load unpacked** and choose the directory containing `manifest.json`.
3. Refresh an open GitHub file or documentation page. Keep the directory in place. After changing the files, reload the extension and refresh the page.

Chrome asks for site access because the content script runs on HTTP and HTTPS pages. You can restrict access to specific sites in Chrome. The extension reads code locally. At installation, browser startup and hourly it checks the [public syntax JSON](https://raw.githubusercontent.com/orimovo/kscript-libraries/main/libraries/kscript-chrome/extension/syntax.json) without cookies or page contents. It caches valid keywords, types and literals, falling back to the bundled JSON offline. Strings, comments, numbers and operators use packaged scanner logic. Changes to that logic need an extension update. No LSP is required. It uses CSS highlights so copying and line links keep working.

## What gets coloured

- GitHub `.kscript` source rows, diffs with file path metadata and KScript Markdown fences.
- Code marked with `language-kscript`, `lang-kscript`, `data-lang="kscript"` or `data-language="kscript"`.
- Unlabelled preformatted examples with a KScript package import or a combination of KScript syntax clues.

The extension skips editable code and common existing token markup. For reliable detection, label the block. The scanner handles comments, strings, fenced text, keywords, calls, types, handles, numbers, money and durations. It colours interpolated strings as a whole. It limits highlighting to 500,000 characters per page. Virtualised files and partial diffs may lack earlier multiline context.

## Publish a sample from KScript

The optional library helper uses `kscript/html` to escape source and label a code block. The output works without the extension.

~~~kscript
import "kscript/chrome" as chrome
let sample = chrome.codeBlock('echo "<hello>"')
assert(sample->contains("&lt;hello&gt;"))
echo sample
~~~

## Build and test

From the repository root with Python 3 and Node.js, choose an unused output directory.

~~~sh
python3 -B tools/builds.py chrome --output target/chrome
unzip target/chrome/kscript-chrome.zip -d target/chrome-unpacked
node libraries/kscript-chrome/ci/browser.cjs target/chrome-unpacked
~~~

The build runs the scanner tests. The separate browser test requires Playwright with its Chromium build. It loads the unpacked extension in a temporary profile and intercepts requests with local fixtures.
