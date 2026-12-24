# Decisions to review

Made while building the customer part (December 2026), without asking first. Each can be changed.

| Decision | Why | To change it |
|---|---|---|
| Orange `#d63a12` and the Be Vietnam Pro font | The layout follows cticket.vn, its colours, logo and pictures do not | `src/styles.css` |
| Seats are picked by section, then on a grid | The backend has no seat coordinates. The organizer's seat map picture shows where a section is | Needs coordinates in the backend |
| The login token is in `localStorage` | The API takes a bearer token and no cookie. A script injected into the page could read it, so no HTML from users is ever rendered | Needs cookies in the backend |
| The unfinished hold is remembered on the device | A customer who comes back would otherwise see their own seats as taken | `Buy.tsx` |
| The payment QR disappears after 5 minutes, though the order stays open up to 6 more | The backend waits longer for money already on its way. Someone who has not paid can cancel and start again | `Order.tsx` |
| A ticket's QR is shown only after a tap | Whoever shows the code first gets in | `Ticket.tsx` |
| One card per show, not per event | It is what `GET /shows` returns | Group in `Home.tsx` |
| The banner is the next events that have a poster | No admin tool chooses them | Needs a field in the backend |
| Six genres: music, fan meeting, theater, sports, community, other | The categories cticket.vn has, less the ones EventHub is not for | `GENRES` in the backend and in `format.ts` |
| Search needs Vietnamese accents | Plain title match in the database | `unaccent` in the backend |
| The organizer's name is not shown | The API does not return it: today it is a person's name | A public name for organizers |
| Vietnamese only | | |

## Not done yet

- The terms and the data policy are placeholders until a lawyer writes them.
- There is no page to give a bank account for a refund: the backend has no endpoint for it.
- Pages for organizers, gate staff and admins.
- Hosting, a Content-Security-Policy, error reports, and browser tests in CI.
