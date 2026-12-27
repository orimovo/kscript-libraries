# An account key sees only the fields that it names

The operator now names, in `accounts.fields`, what an application sees of an account. The application keeps its own fields in a model of its own, keyed on the subject.

## Breaking changes

- **A key sees no account field until `fields` names it.** Before, it saw every field. Add `"fields": ["email", "name", "facts", "createdAt", "updatedAt", "verifiedAt"]` to keep what it saw.
- `auth.accounts(key)` gives an `auth.Account` and not an `auth.User`. Its `address`, `name` and `facts` can be null. `auth.verified` does not take one: read `verifiedAt`.
- `kscript/auth` 0.1.0-rc.25 and `kscript-services` 0.1.0-rc.42 go together. Update both.

## Added

- `findSubjects`, up to 100 accounts at once.
- `deleted`, the subjects of deleted accounts. A deletion by an earlier provider is not in it.

## Limit

`fields` limits reading. A key with `signIn` or `manage` can act as a person.
