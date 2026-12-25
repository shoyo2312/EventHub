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
| A page that needs a part which is gone reloads itself three times: at once, after 3 seconds and after 8 | A deploy takes the old files away, and for some seconds not every copy of the website has the new ones | `outdated.ts` |
| Countdowns and "on sale" follow the server's clock, not the device's | Phones are minutes off, and the sale opens for everyone at the same second | `clock.ts` |
| A page about an event asks for it again every minute | A show can be moved or cancelled while someone looks at it, picks seats or pays | `useEvent` in `hooks.ts` |
| On a computer the button to buy stands above the prices | A stadium has more prices than fit on a screen | `Event.tsx` |
| When the server is busy, pages wait and ask again by themselves, as long as it says to | Everyone pressing "try again" at once is what keeps it busy | `retry` in `client.ts` |
| Pressing twice sends one request | The second press gets the answer of the first. A hold and an order also carry a key, so even a reload does not make two | `once` in `client.ts` |
| Pictures are made small in the organizer's browser: a poster 1,600 pixels wide, the seats' picture 2,400 | A photo from a phone is 5 MB and every customer would load it. People zoom in on the seats' picture | `pictures.ts` |
| They are sent as JPEG, not WebP | Safari cannot write WebP, and the poster is also the picture Facebook, LinkedIn and Zalo show with a link | `pictures.ts` |
| Three weights of the font, and its files in another order than the package has them | It loads 102 kB instead of 190 | `fonts.css` |
| What comes after choosing an event is a file of its own, loaded three seconds after the first page | A visitor who only looks around does not wait for it, and "buy" still opens at once | `customer.ts` |
| A page that breaks tells the server: the message, the page and the place in our files | Nobody would know otherwise. Not sent: the query of the address, what someone typed, an email address, a token | `report.ts` |
| Among the seats the arrow keys move, and Tab leaves | A section has up to 1,000 seats, and "hold" comes after them | `SeatGrid.tsx` |
| Before something that cannot be undone, the focus goes to the harmless answer | Pressing Enter twice by mistake then does nothing | `ConfirmButton` in `ui.tsx` |
| The waiting room's title shows how many people are ahead, then "Tới lượt bạn" | People wait in another tab | `WaitingRoom.tsx`, `Buy.tsx` |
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
- Safari was tried only on a simulated iPhone SE with iOS 26.2: a purchase, an organizer's draft with
  its poster, and the gate, which has no camera there. Not on a real iPhone, and not on a Mac.
- Nobody has used the site with a real screen reader (VoiceOver, NVDA, TalkBack). axe and the
  keyboard tests find what a program can find.
- Pictures uploaded before they were made small in the browser stay as large as they are.
