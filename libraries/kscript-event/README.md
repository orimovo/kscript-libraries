# kscript/event

Say that something happened, and let several jobs react. Each job that listens gets a job of its own on its queue, run by [kscript worker](../kscript-worker/README.md). One that fails is retried alone.

```kscript
import "kscript/event" as event
import "kscript/job" as job
import "kscript/queue" as queue

queue Mail {}

event OrderPlaced {
    id: int
}

job Receipt(queues: [Mail], on: OrderPlaced) {
    id: int

    fn handle(item: Receipt): bool => item.id > 0
}

// What would be queued, without a queue. In the program: OrderPlaced->happened(id: 7)
let recorded = job.fake()->addAll(OrderPlaced->listeners(id: 7))
echo recorded->count(Receipt)
```

⚠️ An event is stored with its jobs, so an event block takes no `hidden` field, and no `private set` field from the KScript that tells the library about it.

## Listener files

Put each listener in a file of the `listeners` folder. It is found by itself: no import and no list.

```kscript fragment
// events.kscript
import "kscript/event" as event
import "kscript/queue" as queue

export queue Mail {}
export event OrderPlaced {
    id: int
    note: string
}
```

```kscript fragment
// listeners/receipt.kscript
import "kscript/job" as job
import "../events.kscript" as events

export job Receipt(queues: [events.Mail], on: events.OrderPlaced) {
    id: int

    fn handle(item: Receipt): bool => item.id > 0
}
```

```kscript fragment
// main.kscript
import "kscript/event" as event
import "./events.kscript" as events

events.OrderPlaced->happened(id: 7, note: "gift", key: "order-7")
```

`"paths": {"listeners": "app/listeners"}` in `kscript.json` moves the folder. A job with `on:` in another file of the program listens too.

| Piece | Behaviour |
| --- | --- |
| `event Name { fields }` | Declares what can happen, and what is known of it |
| `job X(queues: [..], on: Name)` | Listens. It declares the fields that it wants, with the same types. It may take a field as one that can be null |
| `Name->happened(fields…, key:)` | Queues every listener on its first queue and returns the job IDs. Without a listener it queues nothing and asks no store |
| `Name->listeners(fields…, key:)` | The same jobs as data: check them with `job.fake()->addAll(..)`, or send them with `job.sendAll` |
| `key:` | A repeat adds nothing for a listener whose job still waits, runs or failed. A finished one runs again |
| `EventError` | A listener wants a field that the event does not give, two listeners have one name, two events have one name and different fields, or a key over 256 bytes. Nothing is queued |

## Limits

| Limit | |
| --- | --- |
| ⚠️ Not one step | The jobs are queued one after another. When the store fails halfway, give a `key` and say it again |
| `--jobs now` | An event with listeners stops with an error. Test with `job.fake()` |
| ⚠️ Event names | An event is known by its name and fields alone. Two `event Deleted { id: int }` in two files are **one** event: saying either runs the listeners of both, and nothing warns. Name each event after its subject, such as `BookDeleted` |
| Listener names | Give each listener its own name |
| Rights | The same as `kscript/job`: `"service": true` for `kscript/event`, `kscript/job` and `kscript/queue` in `kscript.json` |

Tested by [events.py](../../tests/events.py).
