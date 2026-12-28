# A failure on its way was told as mailed

28 December. Libraries main was red in `tests/report.py`, with a different line each run.

The thread of the mail provider that looks for waiting failures could take a new one before the request that recorded it. That request then found nothing to send and answered that the failure was mailed. A burst also started a send task for every failure, also with nothing to send, so another mail could find no free slot.

The request now records the failure and takes its letter in one transaction, and starts a task only when it has a letter. Where no slot is free it gives the letter back.

`tests/report.py` against the old provider failed 7 of 16 runs, eight at once, with the two answers seen in CI's case. With the change, 35 of 35 passed. A unit test holds who takes the letter. Not run: macOS, Windows. The earlier `busy` result was not reproduced here.
