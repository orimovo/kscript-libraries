# retry, socket test helpers and clock, apart from the socket change

Split from libs #414 so these can ship before a release with the new socket digest. retry also caps its first wait at a minute. All package tests and examples passed with a compiler built from lang 512b3009 (344).
