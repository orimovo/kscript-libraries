# Chat in KScript

Use a list of typed messages with an offline fake or a configured HTTP endpoint. This package accepts text replies. Model output stays untrusted text. Never pass it straight to an HTML renderer as trusted markup, a command runner or a deployment tool.

## Set up a project

For a local checkout copy the following five packages into your project. Save this manifest as `kscript.json`. Both the public wrapper and the [HTTP client](../kscript-client/README.md) need an explicit service delegation. The fake works without a runtime provider.

```json
{
  "schemaVersion": 1,
  "dependencies": {
    "kscript/ai": {"path": "kscript-ai", "service": true},
    "kscript/client": {"path": "kscript-client", "service": true},
    "kscript/http": {"path": "kscript-http"},
    "kscript/json": {"path": "kscript-json"},
    "kscript/service": {"path": "kscript-service"}
  }
}
```

Save this example as `main.kscript`. Run `kscript lock main.kscript` and `kscript run main.kscript --locked`.

```kscript
import "kscript/ai" as ai

let turns = [
    ai.message(ai.Role.system, "Use a single sentence."),
    ai.message(ai.Role.user, "What does a compiler do?")
]
let reply = ai.fake(turns, "It translates your program.")
if not reply.ok => throw Chat "The chat request failed"
echo reply.text
```

## Send a request

Use a [configured provider](../../services/README.md) version 0.1.0-rc.3 or later. Grant only the exact server origin. Keep the endpoint under application control and never commit bearer credentials. Pass a key as a [setting](../kscript-settings/README.md) that is `hidden string`: `token: App.aiKey`. Replace the fake call with the following line to use an Ollama server on loopback.

```kscript
let reply = ai.chat("http://127.0.0.1:11434/api/chat", "my-model", turns, ai.Adapter.ollama, limit: 128)
```

Refresh the lock. Run `kscript run main.kscript --service /absolute/path/to/kscript-services --locked`. Check `reply.ok` before reading `reply.text`. A failed request returns an empty answer and a short `code` such as `input`, `denied`, `timeout`, `http` or `protocol`.

| Adapter | Request format | Reply string |
| --- | --- | --- |
| `ai.Adapter.completions` (default) | Non-streaming chat completions with `max_tokens` and optional `token` | `/choices/0/message/content` |
| `ai.Adapter.ollama` | Non-streaming chat with `options.num_predict` | `/message/content` |

A conversation can contain up to 64 messages and 16,384 characters. The output token request ranges from 1 to 4,096 with a default of 512. The client limits the response to 512 KiB and waits up to 3.5 seconds. Slow inference, streaming and tool calls need a different transport. The [tests](../../tests/ai.py) check both protocols against a private HTTP fixture on VM and standalone builds. They send no prompts to external models.
