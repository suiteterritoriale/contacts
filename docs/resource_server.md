# External API (resource server)

Other Suite apps (Drive, Docs, Messages...) suggest people and groups in
their share modals from **Contacts**. They call `/external_api/v1.0/` on
behalf of their user, with the **access token that user logged in with**:
Contacts is an OAuth 2.0 *resource server* and checks each token by
introspection at the authorization server (ProConnect, Keycloak in dev).

What a user gets here is what they see in Contacts: their personal book,
their organization's book (synced rows included), with their overlays in
place of the rows they cover. Contacts is the only source of suggestions:
a person shows up if they exist as a contact.

```
 Drive share modal ──▶ Drive backend ──▶ GET /external_api/v1.0/search/?q=mar
   (session cookie)     (stored user        Authorization: Bearer <user token>
                         access token)              │
                                                    ▼
                                   introspection (cached), then the search
```

The consumer's backend makes the authenticated calls, with the access token
stored in its session (`OIDC_STORE_ACCESS_TOKEN`). No CORS, no token in the
frontend. The browser only loads the photo URLs of the cards (see
[Photos](#get-photostoken)).

| Endpoint | Purpose |
| --- | --- |
| `GET  /external_api/v1.0/search/` | contacts **and** groups in one ranked list |
| `POST /external_api/v1.0/interactions/` | "the user just shared with, wrote to, invited... these": feeds the ranking |
| `POST /external_api/v1.0/interactions/history/` | the past interactions that another app knows, with a service channel |
| `GET  /external_api/v1.0/groups/{id}/members/` | expand a group into people, for apps that invite one by one |
| `POST /external_api/v1.0/contacts/` | "Add as contact": save an address in the user's contacts |
| `PATCH /external_api/v1.0/contacts/{uid}/` | change a contact of the user with a partial card |
| `GET  /external_api/v1.0/photos/{token}/` | a photo stored in Contacts, from the signed URL of a card |

The OpenAPI schema is served at `/external_api/v1.0/swagger.json` (UI at
`/external_api/v1.0/swagger/`) when `USE_SWAGGER` or `DEBUG` is on, as in
the `Development` configuration. `USE_SWAGGER` is a settings attribute, not
an environment variable. The schema is separate from
the web app's schema, so the frontend client doesn't list these endpoints.

## Configuration

| Env var | Default | |
| --- | --- | --- |
| `OIDC_RESOURCE_SERVER_ENABLED` | `False` | mounts `/external_api/` |
| `OIDC_OP_URL` | | issuer of the authorization server |
| `OIDC_OP_INTROSPECTION_ENDPOINT` | | RFC 7662 introspection URL |
| `OIDC_RS_CLIENT_ID` / `OIDC_RS_CLIENT_SECRET` | | Contacts' own credentials at the authorization server, used to introspect |
| `OIDC_RS_INTROSPECTION_AUTH_METHOD` | `client_secret_post` | how the introspection request sends these credentials: `client_secret_post` (form body) or `client_secret_basic` (`Authorization: Basic` header). |
| `OIDC_RS_ALLOWED_AUDIENCES` | `[]` | apps allowed to call, e.g. `drive,docs` |
| `OIDC_RS_AUDIENCE_CLAIM` | `client_id` | introspection claim naming the app a token was issued to |
| `OIDC_RS_SCOPES` | `openid` | a token must carry at least one of them |
| `OIDC_RS_CREATE_USER` | `False` | create the user of an unknown `sub`, see [Who may call](#who-may-call) |
| `OIDC_RS_INTROSPECTION_CACHE_TIMEOUT` | `60` | seconds an introspection is reused; `0` turns the cache off |
| `OIDC_RS_BACKEND_CLASS` | `core.authentication.resource_server.ContactsResourceServerBackend` | |
| `JSCONTACT_VENDOR_PREFIX` | `numerique.gouv.fr` | domain prefix of the cards' vendor properties (`numerique.gouv.fr:scope`); part of the contract, see [Cards](#cards-jscontact) |
| `EXTERNAL_API` | all enabled | endpoints served, and the interaction kinds each app may report (see below) |
| `INTERACTION_KINDS` | see [Interaction kinds](#interaction-kinds) | weight of each kind, and whether it collects addresses |
| `INTERACTION_MASS_THRESHOLD` | `10` | past this many people, an interaction adds its kind's weight times `threshold / n` per person |
| `INTERACTION_HALF_LIFE_DAYS` | `30` | ranking decay, see below |
| `CORRESPONDENTS_RANK_WEIGHT` | `0.5` | factor on the rank of a collected address in the search, see [Ranking](#ranking) |
| `SEARCH_STATEMENT_TIMEOUT_MS` | `300` | time limit of each SQL statement of a search, in milliseconds |
| `APP_URL` | `""` | public URL of the backend (`https://contacts.example.org`). The photo URLs of the cards start with it. Empty: the cards leave out the photos stored in Contacts |
| `EXTERNAL_API_PHOTO_URL_MAX_AGE` | `3600` | maximum validity of the photo URLs of the cards, in seconds, see [Photos](#get-photostoken) |
| `API_EXTERNAL_SEARCH_THROTTLE_RATE` | `300/minute` | per user |
| `API_EXTERNAL_INTERACTIONS_THROTTLE_RATE` | `60/minute` | per user |
| `API_EXTERNAL_INTERACTIONS_CHANNEL_THROTTLE_RATE` | `1200/minute` | per service channel |
| `API_EXTERNAL_GROUP_MEMBERS_THROTTLE_RATE` | `120/minute` | per user |
| `API_EXTERNAL_CONTACTS_THROTTLE_RATE` | `30/minute` | per user |

`EXTERNAL_API` replaces the whole default when set, so give every key. The
value is a Python dict literal (`True`, not `true`):

```python
{
  "search": {"enabled": True},
  "interactions": {
    "enabled": True,
    "kinds": {
      "drive": ["share"],
      "docs": ["share", "mention"],
      "messages": ["email_sent", "email_received"],
      "calendars": ["event_invite"]
    },
    "channel_kinds": ["email_sent", "email_received", "event_invite"]
  },
  "group_members": {"enabled": True},
  "contacts": {"enabled": True},
  "update_contact": {"enabled": True}
}
```

### What the authorization server must do

- **Register Contacts as a resource server**, with the credentials above,
  allowed to introspect the consumer apps' tokens.
- **Put Contacts in the token audience.** Keycloak (26.x) answers
  `{"active": false}` to a client introspecting a token whose `aud` doesn't
  name it. In Keycloak, add an *audience* mapper (`oidc-audience-mapper`,
  included client audience `contacts`) to each consumer client, as the dev
  realm does for `drive`.
- Return `sub` (matched to the Contacts user) and the audience claim.
- With `OIDC_RS_CREATE_USER`: return `email` and the
  [organization claim](organizations.md) at userinfo for a consumer app's
  token.

### Who may call

A request is served when all of these hold, in order:

1. A `Bearer` token is present and the authorization server says it is
   active, with one of `OIDC_RS_SCOPES`: else **401**.
2. Its `sub` is an active Contacts user: else **401**. With
   `OIDC_RS_CREATE_USER`, an unknown `sub` from an allowed app gets a new
   user, created from the userinfo as at a first login. The same goes for a
   user that another app
   [created ahead](#users-who-never-came-to-contacts): they are unknown here
   until their first visit.
3. The app it was issued to is in `OIDC_RS_ALLOWED_AUDIENCES`: else **403**.
4. The user passes the `can_access` entitlement: else **403**.

A session cookie is never accepted here, and a channel key (`X-Channel-Id`)
only on `POST /interactions/` (see
[Events without a user](#events-without-a-user-service-channels)) and
[`POST /interactions/history/`](#post-interactionshistory). If the
authorization server is unreachable, the answer is **503**: the caller
should retry, not refresh its token.

### Introspection cache

A share modal searches on every keystroke; without a cache each one would
wait for the authorization server first. A successful introspection is kept
in the Django cache (Redis) for `OIDC_RS_INTROSPECTION_CACHE_TIMEOUT`
seconds, under a SHA-256 of the token (never the token itself), and never
past the token's own `exp`. Contacts does not cache a token that the
introspection rejects. The subsequent checks (the user, the app, the
entitlement) run on each request, with or without the cache.

Trade-off: a token revoked at the authorization server keeps working here
until its entry expires (60 s by default).

## Endpoints

### Cards (JSContact)

Contacts and groups are **JSContact cards** ([RFC 9553](https://www.rfc-editor.org/rfc/rfc9553)),
the IETF's JSON format for contact data, so apps read them with the
standard's vocabulary. A card carries only what a picker needs; properties
with nothing to say are left out.

```json
{
  "@type": "Card",
  "version": "1.0",
  "uid": "urn:uuid:79aa8714-94af-4ea5-8fc3-55673153af3e",
  "kind": "individual",
  "name": {
    "full": "Félix Marchand",
    "components": [{"kind": "given", "value": "Félix"}, {"kind": "surname", "value": "Marchand"}]
  },
  "emails": {
    "e1": {"address": "felix.marchand@brigny.example", "contexts": {"work": true}, "pref": 1},
    "e2": {"address": "felix@home.example", "contexts": {"private": true}}
  },
  "organizations": {"o1": {"name": "Mairie de Brigny", "units": [{"name": "Conseil"}]}},
  "titles": {"t1": {"kind": "title", "name": "Conseiller municipal"}},
  "media": {"m1": {"kind": "photo", "uri": "https://cdn.example/felix.png"}},
  "numerique.gouv.fr:scope": "personal",
  "numerique.gouv.fr:source": ""
}
```

| Contacts | Card |
| --- | --- |
| id | `uid`: `urn:uuid:<id>`; an overlay has its own |
| person (kind `individual` or not stated) / structure (kind `org`) / group | `kind`: `individual` / `org` / `group`; a collected address is `individual` |
| displayed name | `name.full` |
| prefix, given, middle, family name, suffix | `name.components`: `title`, `given`, `given2`, `surname`, `credential` |
| nickname | `nicknames.k1.name` |
| form of address | first `title` name component (`M.` / `Mme`), and `numerique.gouv.fr:formOfAddress` (`mr` / `ms`) |
| emails | `emails` by id (`e1`…): type `work` → `contexts.work`, `home` or `private` → `contexts.private`, `other` or none → neither, any other text → `label`; the first one has `pref: 1` |
| company, department | `organizations.o1.name`, `.units[0].name` |
| job title | `titles.t1` |
| photo | `media.m1.uri`: the https URL, or a signed URL for a photo stored in Contacts (see [Photos](#get-photostoken)) |
| address book: the user's own or the organization's | `numerique.gouv.fr:scope`: `personal` / `organization`; a collected address is `personal`; the private copy that a user keeps of an organization contact is `organization`, but its changes are private to the user |
| synced from | `numerique.gouv.fr:source` (`""` when not synced) |
| collected from the interactions (not in the address book) | `numerique.gouv.fr:isCollected`: `true`; contacts and groups do not have it |
| group members | `numerique.gouv.fr:membersCount`; `members` isn't listed (`GET /groups/{id}/members/` is) |

- **Vendor properties** (RFC 9553, 1.8) carry what JSContact has no
  property for. Their prefix is `JSCONTACT_VENDOR_PREFIX`: changing it
  renames them for every caller.
- **Ids in maps** (`e1`, `o1`…) are positions, stable for a given card, not
  across edits.
- `@type` is only on the card: RFC 9553 makes it optional on nested
  objects.
- **Skip cards whose `kind` you don't know**: new kinds may come without a
  new API version.

### `GET /search/`

| Param | Default | |
| --- | --- | --- |
| `q` | `""` | empty: the user's most picked contacts and groups |
| `kind` | `individual,org,group` | card kinds to return: `individual` (persons, and collected addresses, whose kind is not known), `org` (structures), `group` (groups) |
| `limit` | `10` | 1 to 50 |

Each word of `q` must match, accents and case ignored. A word matches the
**start of a word** at any length, and the **inside of a word** from 3
characters. Addresses are also split into words, so "dubois" finds
`claire.dubois@…`. A query made of digits looks up phone numbers.

Contacts without an email are left out (apps invite by email), and so is
the user's own card. The **collected addresses** of the user (see
[`POST /interactions/`](#post-interactions)) come with the contacts, with
`numerique.gouv.fr:isCollected`. Order:

1. what the user picked in the last 180 days, by decayed rank (see
   [Ranking](#ranking));
2. the user's favorites;
3. a word starts with the query;
4. the query inside a word;

then alphabetical within each. The order is the contract: no score is
returned.

```json
{
  "results": [
    {"@type": "Card", "version": "1.0", "uid": "urn:uuid:79aa…",
     "kind": "individual", "name": {"full": "Félix Marchand"},
     "emails": {"e1": {"address": "felix.marchand@brigny.example",
                       "contexts": {"work": true}, "pref": 1}},
     "numerique.gouv.fr:scope": "personal", "numerique.gouv.fr:source": ""},
    {"@type": "Card", "version": "1.0", "uid": "urn:uuid:a41f…",
     "kind": "org", "name": {"full": "Médiathèque de Brigny"},
     "emails": {"e1": {"address": "mediatheque@brigny.example", "pref": 1}},
     "numerique.gouv.fr:scope": "organization", "numerique.gouv.fr:source": ""},
    {"@type": "Card", "version": "1.0", "uid": "urn:uuid:5d0b…",
     "kind": "group", "name": {"full": "Marchés publics"},
     "emails": {"e1": {"address": "marches@brigny.example", "pref": 1}},
     "numerique.gouv.fr:scope": "organization", "numerique.gouv.fr:source": "",
     "numerique.gouv.fr:membersCount": 6}
  ]
}
```

### `POST /interactions/`

One call is **one event** (a share, a message, an invitation) and the people
or groups in it. Called by the consumer's backend **after the event
happened**, so the ranking reflects real shares and messages, not clicks.

```json
{
  "kind": "email_sent",
  "items": [
    {"uid": "urn:uuid:79aa…"},
    {"uid": "urn:uuid:02e2…"},
    {"email": "bob.martin@example.org", "name": "Bob Martin"}
  ]
}
```

- **`kind`**: what happened, `share` when left out (see
  [Interaction kinds](#interaction-kinds)). An app may only report the kinds
  `EXTERNAL_API` lists for it, else **403**: Drive can't report emails.
- **Items by uid**: for an app whose user picked from `GET /search/`; send
  the card's `uid` back as is. Contacts, groups and collected addresses alike.
  Contacts looks up a uid in each table and expects at most one match: the
  ids are random UUIDs.
  The uid of a card with `numerique.gouv.fr:isCollected` is valid only
  while the address is collected. When the address becomes a contact, that
  uid matches nothing. Use it to tell the results apart. To report an
  interaction, send the address (`email`, and `name`): it still counts
  after the address becomes a contact. Do not store that uid.
- **Items by address** (`email`): for an app that only knows addresses
  (Messages, Calendars). Contacts finds the row behind it: a contact the user
  sees with that address, their own cards before the organization's, then a
  group with that address (a shared mailbox). The user's own address is
  ignored.
- **Collected addresses**: when an address matches no contact and no
  group, Contacts can keep it for the user. This is a collected address.
  The web app shows these addresses on the "Other contacts" page.
  - Only the user sees their collected addresses. They are not in the
    address book. The search suggests them.
  - Only a kind that collects adds a new address (see
    [Interaction kinds](#interaction-kinds)). `email_received` does not
    collect, because anyone can send an email to the user.
  - A kind that does not collect adds to the score of an address that
    Contacts already keeps. It does not add a new address.
  - An item by address can have a `name`, for example "Bob Martin" from
    `Bob Martin <bob@example.org>`. Contacts shows this name with the
    collected address. Contacts keeps the first name that it gets. A later
    item with a different name does not change it.
  - Contacts keeps an address only one time for a user. It compares
    addresses in lower case: `Bob@example.org` and `bob@example.org` are
    the same address.
  - The user can add the address to their contacts: with
    [`POST /contacts/`](#post-contacts), or on the "Other contacts" page of
    the web app. The collected address then becomes the new contact at
    once, and the contact gets its score.
  - The user can also get a contact with the address in another way, for
    example when a contact of the organization gets it. The same change
    then occurs in the background, so it can take some time. In that time,
    the search can suggest the same person two times: as a contact and as
    a collected address.
  - A call to this endpoint during this change waits for it, so its score
    is not lost.

Answers `204`. 1 to 50 items with a user token, 500 with a channel; each
item is exactly one `uid` or one `email` (with an optional `name`). Uids the user can't see are
ignored, so the answer never tells whether a row exists. Two items
that resolve to the same row (a uid and an address) count once. Before the
move of a collected address to a new contact, the address and the contact
are two rows: an item for each counts on each. An interaction with
an overlay counts for the row it covers; with a group, for the group, not
its members.

#### Interaction kinds

| Kind | Weight | Collects | Reported by |
| --- | ---: | --- | --- |
| `share` | 1 | yes | Drive, Docs, after a share |
| `email_sent` | 1 | yes | Messages, for each To / Cc recipient |
| `event_invite` | 1 | yes | Calendars |
| `mention` | 0.5 | yes | Docs (@mention) |
| `email_received` | 0.2 | no | Messages, server side (a channel) |
| `added_as_contact` | 2 | no | Contacts itself, see `POST /contacts/` |

Writing to someone says more than receiving mail from them. In an event
with more than `INTERACTION_MASS_THRESHOLD` people (10), each person gets
the kind's weight times `threshold / n`. A message to 200 people says little
about any of them. Addresses matching nothing still count as people in the
event.

`INTERACTION_KINDS` sets the weights and the kinds that collect, for
example `{"share": {"weight": 1.0, "collects": True}, ...}`. A kind that
collects adds an unknown address to the collected addresses of the user. Like
`EXTERNAL_API`, the value is a Python dict literal, and it replaces the
whole default. Thus the value must list each kind, with its `collects`. A kind that is not in the value answers **400**. A weight of `0`
adds nothing to the score. But Contacts still records the interaction, and
the card stays in the recent picks of the user.

#### Events without a user (service channels)

Some events happen on a server with no user session: Messages receives mail
when nobody is logged in, so it has no access token. It reports them with a
service channel holding the `interactions:write` scope, naming the user
with `on_behalf_of` (in the body), like the other channel endpoints:

```bash
python manage.py create_channel --name "Messages interactions" \
  --scope-level global --scopes interactions:write
```

```http
POST /external_api/v1.0/interactions/
X-Channel-Id: <channel id>
X-API-Key: <key>

{"kind": "email_received", "on_behalf_of": "alice@brigny.example",
 "items": [{"email": "bob.martin@example.org"}]}
```

A channel may report `EXTERNAL_API["interactions"]["channel_kinds"]`, up to
500 items per call, and is rate limited per channel. An organization
channel only acts for its organization's users. With a user token,
`on_behalf_of` is ignored.

`on_behalf_of` is the email of the user, or their `sub`. The caller can also
send both: the email in `on_behalf_of`, and the `sub` at the identity provider
in `sub`. The `sub` then comes first, as at a login: an email can pass from one
person to another. Both can be in the query string too, but an address in a URL
ends up in the access logs: prefer the body.

A `403` has several causes. Its `code` tells them apart:

| `errors[0].code` | Cause | The caller should |
| --- | --- | --- |
| `unknown_user` | no active user, or several, for `on_behalf_of` | go on with its next user |
| `permission_denied` | the channel lacks the scope, may not report this kind, or acts for another organization | stop: the next calls will fail too |

#### Users who never came to Contacts

A user gets an account at their first visit: a login, or the first call with
their token. Before that, a report for them is refused (`unknown_user`). A
channel can create the account ahead when all of these hold:

- it is a `global` channel, with the `interactions:create_user` scope next to
  `interactions:write`;
- the call gives the user's `sub`, and their email in `on_behalf_of`;
- the kind [collects](#interaction-kinds). `email_received` does not: a spam
  would be enough to create an account;
- no user, even inactive, has this `sub` or this email.

```bash
python manage.py create_channel --name "Messages interactions" \
  --scope-level global --scopes interactions:write,interactions:create_user
```

This user has no [organization](organizations.md), so they see no directory and
have no address book: only collected addresses, with their score. CardDAV
refuses them. Their first visit gives them their organization, their claims and
the predefined labels. The collected addresses that are in the directory
then merge into their contact.

Set `OIDC_RS_CREATE_USER` to `True` with this scope. The first call of an app
with the token of the user then completes the account, and the user does not
have to open Contacts. When it is off, their token gets a `401` until they log
in to Contacts.

**Before you grant `interactions:create_user`**, check that the calling app and
Contacts get the same `sub` for the same person. With different ones, the first
login finds the account by email only. When
`OIDC_FALLBACK_TO_EMAIL_FOR_IDENTIFICATION` is off, that login is refused: the
account created ahead locks the person out of Contacts.

When `OIDC_ALLOW_DUPLICATE_EMAILS` is on, an unknown `sub` never matches a user
by email. If another user has the email, the answer is `unknown_user`, and no
account is created. Send the history again after the first login of the person.

### `POST /interactions/history/`

The whole history of a user with some addresses, for what `/interactions/` did
not get: the emails sent before the app reported them, those of an imported
mailbox, the reports lost in an outage. For service channels with
`interactions:write` only.

```http
POST /external_api/v1.0/interactions/history/
X-Channel-Id: <channel id>
X-API-Key: <key>

{
  "kind": "email_sent",
  "on_behalf_of": "alice@brigny.example",
  "sub": "<sub of the user, optional>",
  "items": [
    {"email": "bob@example.org", "name": "Bob Martin",
     "count": 312,
     "last_at": "2026-12-01T09:00:00Z",
     "recent": [{"at": "2026-12-01T09:00:00Z", "people": 2},
                {"at": "2026-11-20T16:40:00Z", "people": 1}]}
  ]
}
```

| Field | |
| --- | --- |
| `kind` | required; the kinds of `channel_kinds`, as for `/interactions/` |
| `on_behalf_of`, `sub` | as for `/interactions/`, in the body or the query string |
| `email`, `name` | as for `/interactions/`; no `uid` here |
| `count` | all the events with the address, whatever their age; up to 4,000,000 |
| `last_at` | the date of the last one |
| `recent` | the date and the number of people of the events of the last 12 months. Without any, `last_at` counts as one event with one person |

Answers `204`, up to 500 addresses and 10,000 dates per call. A call is taken
whole or not at all.

- **The higher value stays, never the sum.** Contacts computes the score of the
  history, then keeps the higher of its own values and those, apart for the
  score, the count and the date. Thus the same call can be sent again, an
  event already reported does not count twice, and the next call makes up for
  a lost report.
- Contacts keeps one score per person, for all the kinds and all the apps. The
  history is compared with that whole score, not with the part of its own kind.
  When the person already has as many points from elsewhere (a share in Drive,
  or the `email_received` of the same app), the history adds nothing, and a
  lost report is not made up for.
- **Send all the addresses of a person in one call when you can.** The
  histories of several addresses of one contact add up within a call. Between
  two calls, the higher one stays.
- An address that differs only by its case is the same address: its histories
  add up too.
- A date in the future counts as now, without an error: the date of an imported
  email comes from its `Date` header, which can be wrong.
- Send dates, not a score: the half-life, the weights and the mass threshold
  are settings of Contacts. With a half-life of 30 days, an event of a year
  ago weighs 0.0002, so 12 months are enough.
- The other calls for the same user wait for the end of this one. A call with
  500 new addresses takes a few seconds: use a long timeout, and send the calls
  of a user one after the other.

### `POST /contacts/`

"Add as contact" buttons (a sender in Messages, a share recipient in Drive):

```json
{"email": "bob.martin@example.org", "name": "Bob Martin"}
```

- **`201`** with the card of a new personal contact of the user. `name` is
  optional: without it the contact shows its address. The collected address,
  if any, goes away. The new contact gets its score.
- **`200`** with the card of the contact the user already sees under that address,
  their own or the organization's: calling twice is harmless. That contact
  gets the score of the collected address, if any.
- **`400`** for an invalid address or the user's own.

To change a contact that exists, use
[`PATCH /contacts/{uid}/`](#patch-contactsuid).

A new contact gets a one-time boost in the ranking (`added_as_contact`):
saving someone says they matter.

### `PATCH /contacts/{uid}/`

Changes a contact of the user. The body is a partial card, with the
properties of [Cards](#cards-jscontact):

```json
{"name": {"full": "Robert Martin"},
 "titles": {"t1": {"kind": "title", "name": "Conseiller municipal"}}}
```

- A property in the body replaces the old value as a whole: `emails` replaces
  all the addresses. `null` clears it. The other properties do not change.
- `name.full` alone changes only the displayed name, because Contacts cannot
  know which word is the family name. The old components stay, and a person
  with a family name stays sorted by it. To change them, also send
  `name.components`.
- `phones`, `addresses` and `links` are refused: the cards do not show them,
  so an app could delete values that it does not know.

The answer is the changed card. When the user cannot edit the contact (synced,
or the organization's), the change goes in the user's own copy, and the card has
the `uid` of this copy. A contact must keep a name or an email address, else the
answer is `400`.

### `GET /groups/{id}/members/`

Visible, non-trashed members as cards, alphabetical, paginated (`page`,
`page_size`, 100 by default), with the group's card:

```json
{
  "count": 8, "next": null, "previous": null,
  "group": {"@type": "Card", "version": "1.0", "uid": "urn:uuid:02e2…",
            "kind": "group", "name": {"full": "Conseil municipal"},
            "numerique.gouv.fr:scope": "personal", "numerique.gouv.fr:source": "",
            "numerique.gouv.fr:membersCount": 8},
  "results": [
    {"@type": "Card", "version": "1.0", "uid": "urn:uuid:c269…",
     "kind": "individual", "name": {"full": "Amandine Aminoff"},
     "emails": {"e1": {"address": "amandine.aminoff@brigny.example", "pref": 1}}, …},
    {"@type": "Card", "version": "1.0", "uid": "urn:uuid:3c7e…",
     "kind": "individual", "name": {"full": "Louis Garnier"}, …}
  ]
}
```

Members without an email stay, as cards without `emails`, so the app can
tell the user who can't be invited. `404` for a group the user can't see.

### `GET /photos/{token}/`

A photo stored in Contacts (an upload or a vCard import) has no URL of its
own. The card gives a signed URL to this endpoint instead. Put this URL in
`<img src>` as it is: it needs no `Authorization` header.

- A URL stays valid for at least three quarters of
  `EXTERNAL_API_PHOTO_URL_MAX_AGE` after you get the card (45 minutes with
  the default). To show the photo for longer, get the card again. It can
  give the same URL.
- **`404`** when the URL has expired, or when the photo or the contact is
  no longer available.
- The URL starts with `APP_URL`. Without `APP_URL`, the cards do not give
  these photos.

## Ranking

`core.models.Interaction` keeps one row per (user, contact) or (user,
group): a lifetime `count`, and a `score` that loses half its weight every
`INTERACTION_HALF_LIFE_DAYS`, a *frecency* (frequency + recency) score with
exponential decay:

```
on interaction:  score = score × 0.5^(days since last / half-life) + weight
on read:         rank  = score × 0.5^(days since last / half-life)
```

`weight` is the kind's (see [Interaction kinds](#interaction-kinds)). So
someone written to every week this month outranks someone shared with often
a year ago. The decay is applied in SQL when reading: no background
job. A pick of an overlay is stored on the row it covers, like group
memberships, so the history survives dropping the overlay.

The search ranks only what the user picked in the last 180 days
(`MAX_RANKED_AGE` in `core/services/search.py`). An older pick no longer comes
before a favorite: the row comes in the next steps, in alphabetical order. With
an empty query, which has no next step, it is not suggested.

The search multiplies the rank of a collected address by
`CORRESPONDENTS_RANK_WEIGHT` (0.5). So a saved contact comes before a
collected address with the same score. The stored score does not change.
When the address becomes a contact, the contact gets the whole score.

## Performance

Target: **p95 under 50 ms for the search queries** (the database work of
one call), on 1M contacts in total, 200k in one organization, 10k in one
personal book, 5k groups and 10M interactions. Authentication is outside
the target: the first call with a new token waits for the authorization
server, which Contacts doesn't control.

How the search holds it:

- **Word starts, not substrings, for short queries.** `search_text` starts
  every word with a space, so "a word starts with *ma*" is
  `LIKE '% ma%'`, which the trigram index serves from one character on;
  "*ma* anywhere" can't use it below three characters and would read the
  whole index.
- **Small steps that stop early.** Sorting every match by a score would read
  all of them (typing "m" matches a third of a large organization). The
  order above lets the search run as a few queries, each limited to the rows
  still missing, and stop as soon as the response is full. Personal and
  organization books are queried apart, so each walks the
  `(organization, owner, sort_key)` index in order.
- **Rank computed in SQL**, only for the user's 1000 most recent picks of
  each kind (contacts, groups), and only the rows the response needs are
  loaded, with only the columns it shows.
- The member count (`membersCount`) is computed for the returned groups only, from each
  group's own memberships.
- `SEARCH_STATEMENT_TIMEOUT_MS` limits each SQL statement of a search. If
  a statement goes over the limit, the search stops with **503**, so one
  bad plan can't pile up on the database.

### Benchmark

```bash
docker compose exec backend-dev python manage.py seed_benchmark
docker compose exec backend-dev python manage.py benchmark_search
docker compose exec backend-dev python manage.py seed_benchmark --clear
```

`seed_benchmark` fills the database to the target size (in `benchmark-*`
organizations only; options scale it down), then `benchmark_search` calls
the search function directly (no HTTP, no auth) for common and rare queries
and reports p50 / p95 per query. It exits with an error when the overall
p95 reaches `--target-ms` (50 by default). The `kind=org` queries show a
known limit (no index serves them), so the overall p95 does not count them.

The `Search benchmark` workflow (`.github/workflows/benchmark.yml`) does the
same at full size every Monday on `main`, about 30 minutes, mostly seeding.
Run it on demand from the Actions tab (**Run workflow**), or with
`gh workflow run benchmark.yml`. The results table is on the run's summary
page. Its Postgres runs with default settings on shared machines, so compare
its numbers with earlier runs rather than with production.

Measured on a laptop (dev stack, `DEBUG` on), 1,000,035 contacts (210,000
in the user's organization), 10.5M interactions, 20 runs per query, limit 10.
These numbers are from before the search returned collected addresses. Now
most steps send one more query, for the collected addresses:

| Query | Results | SQL queries | p50 ms | p95 ms |
| --- | ---: | ---: | ---: | ---: |
| empty (top picks) | 10 | 3 | 28.3 | 31.0 |
| 1 letter (`m`) | 10 | 3 | 22.2 | 27.0 |
| 2 letters (`ma`) | 10 | 3 | 21.0 | 24.0 |
| common prefix (`mar`) | 10 | 3 | 18.4 | 20.2 |
| common name (`martin`) | 10 | 3 | 18.2 | 19.5 |
| two words (`jean dup`) | 10 | 8 | 32.6 | 34.1 |
| inside a word (`ichel`) | 10 | 3 | 18.6 | 20.9 |
| rare token | 0 | 11 | 39.1 | 41.0 |
| no match | 0 | 11 | 19.8 | 22.7 |
| phone digits (`0612`) | 10 | 8 | 32.1 | 34.5 |
| group word (`service`) | 10 | 9 | 22.5 | 23.7 |
| **all** | | | **22.3** | **38.4** |

Two traps the benchmark caught, kept out since: counting group members
against every contact the user sees (100 ms on a large organization; now
counted from the group's own memberships), and querying both books for
favorites the user doesn't have (now skipped).

## Local development

`env.d/development/backend.defaults` turns the resource server on against
the dev Keycloak, with `drive` as the allowed app and `OIDC_RS_CREATE_USER`
on. The dev realm (`docker/auth/realm.json`) has a `drive` client with the
audience mapper and direct access grants, so a token can be fetched with
curl:

```bash
curl -s http://localhost:8975/realms/contacts/protocol/openid-connect/token \
  -d grant_type=password -d client_id=drive \
  -d client_secret=ThisIsAnExampleKeyForDevPurposeOnly \
  -d username=user1 -d password=user1 -d scope=openid | jq -r .access_token
```

```bash
curl -s "http://localhost:8971/external_api/v1.0/search/?q=mar" \
  -H "Authorization: Bearer $TOKEN" | jq
```

Keycloak imports the realm file only when the realm doesn't exist yet: on
an existing environment, create the `drive` client (with its audience
mapper) in the admin console, or start Keycloak from a fresh database.

## Transactions for external activity

Interaction reports, "Add as contact" requests and contact changes for the
same user run one at a time, so concurrent additions of the same address
reuse the saved contact.
A report commits all its picks together, or none if it fails.
A deleted, inactive or moved user is refused with a 403; the caller must
reauthorize before retrying.
