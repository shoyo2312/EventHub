# Decisions to review

Made while building the customer, organizer, gate and admin parts (December 2026), without asking first. Each can be changed.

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
| Organizers and gate staff use the same site as customers | One login and one thing to host. The API decides who may do what, the pages only hide what would be refused | Separate address in `main.tsx` |
| A missing poster or description is pointed out, but does not stop an event from being sent for review | The backend asks only for a show. Whether the rest is good enough is the admin's call | `Event.tsx` |
| Every section belongs to exactly one ticket category | The backend can price single rows and leave seats out. Sections cover the usual hall, and seats can be blocked afterwards | `NewShow.tsx` |
| A guest gets one seat at a time, and the seat must be blocked first | It is how the backend works | A list of guests needs a new endpoint |
| A refused ticket stays on the screen until someone taps "Quét vé tiếp"; a valid one makes way for the next | Staff must not miss a refusal while the queue moves | `Gate.tsx` |
| Without a network nobody is let in: the gate shows "Chưa kiểm tra được" | Two gates that cannot reach the server would both accept the same ticket | Needs an offline list of tickets in the backend |
| Only organizers see "Hoàn tác lượt quét" | It lets a second person in with the same ticket, and the backend allows only them | |
| The site has no settings of its own. It calls the API at its own address and asks it for the terms version and the bot check's key | One build for staging and production, no CORS, and what is tested is what gets deployed | `siteConfig` in `hooks.ts` |
| A page opened before a deploy reloads itself once when it needs a part that is gone | The files of the old version are no longer on the server | `outdated.ts` |
| Admin pages are part of this site, and open only at the `admin.` address | One thing to build and host. The API for admins stays hidden from the customers' address | `src/pages/admin/` |
| Marking an order as refunded sends no money. The admin sends it at the bank first, ticks a box and writes the bank's transaction number | The backend cannot send money, and the customer is told it is on its way | `Orders.tsx` |
| What cannot be undone (cancelling a show or an order) needs a reason and a ticked box; the rest needs a second tap or a note | A slip there costs customers their tickets | `NoteAction` in `parts.tsx` |
| An admin cannot edit an event while its organizer still can (draft or sent back) | It is how the backend works, so two people never overwrite each other | |
| Admins do not see who came in at the gate, and cannot block seats, invite guests or choose gate staff | The backend gives these to the organizer only | |
| A venue is typed as groups of alike rows and cannot be edited afterwards | Tickets refer to its seats. A mistake is fixed by deleting it before any show uses it | `Venues.tsx` |
| Every order, transfer, event, show and user shows what admins did to it. There is no page with the whole log | The question is nearly always about one of them | `GET /admin/actions` without `target_id` |
| iPhones read QR codes with jsQR (47 kB, loaded when the camera starts) | Safari has no reader of its own. Android's Chrome does, and does not load it | `scan.ts` |

## Not done yet

- The terms and the data policy are placeholders until a lawyer writes them.
- There is no page to give a bank account for a refund: the backend has no endpoint for it.
- The camera was tested in desktop Chrome with a recorded picture of real tickets, with both readers.
  Try it on an iPhone and an Android phone, in the light of a real entrance, before the first event.
- Error reports, and browser tests in CI.
