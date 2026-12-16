const url = "https://raw.githubusercontent.com/orimovo/kscript-libraries/main/libraries/kscript-chrome/extension/syntax.json";

function valid(data) {
  return data?.version === 1 && ["keywords", "types", "literals"].every(name => {
    const words = data[name];
    return Array.isArray(words) && words.length > 0 && words.length <= 512 &&
      words.every(word => typeof word === "string" && /^[A-Za-z_]\w{0,63}$/.test(word));
  });
}

async function update() {
  try {
    const response = await fetch(url, {
      credentials: "omit", redirect: "error", cache: "no-cache",
      referrerPolicy: "no-referrer", signal: AbortSignal.timeout(8000)
    });
    if (!response.ok) return;
    const decoder = new TextDecoder();
    let text = "";
    const reader = response.body.getReader();
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      text += decoder.decode(value, { stream: true });
      if (text.length > 32768) return reader.cancel();
    }
    const rules = JSON.parse(text + decoder.decode());
    if (valid(rules)) await chrome.storage.local.set({ rules });
  } catch {
    // Offline or invalid response. Retain the last known good vocabulary.
  }
}

function start() {
  chrome.alarms.create("syntax", { periodInMinutes: 60 });
  update();
}
chrome.runtime.onInstalled.addListener(start);
chrome.runtime.onStartup.addListener(start);
chrome.alarms.onAlarm.addListener(alarm => {
  if (alarm.name === "syntax") update();
});
chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (message !== "syntax") return;
  fetch(chrome.runtime.getURL("syntax.json")).then(r => r.json()).then(reply);
  return true;
});
