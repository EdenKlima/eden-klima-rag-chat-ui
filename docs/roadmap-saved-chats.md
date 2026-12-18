# Roadmap: saved chats and two audiences

Status: idea, not built. Nothing here is in the code yet.

## 1. Saved chats

Goal: customers or employees can find earlier conversations again, for example a fault they described last week.

What it needs:

- **Login.** The chat is public today and has no user. Saved chats only make sense behind the customer or employee portal login. The chat would receive a signed token from the portal (user id, role) and never handle passwords itself.
- **Storage.** A small database (managed Postgres on DigitalOcean is enough): `chat` (id, user id, brand, created, updated, title), `message` (chat id, role, text, sources, created). No files, no attachments.
- **Retention and privacy.** The questions and answers pass through the DigitalOcean agent provider. The privacy notice must say so, say what is stored, for how long (suggestion: 90 days, then automatic deletion) and who can read it (the user; Eden Klima staff only on request of the user). Do not store IP addresses with the chat. Technician notes may contain customer addresses, so treat the data as personal data.
- **Per-user list.** A side panel with the user's chats (title, date, brand), open, continue.
- **Delete.** A delete button per chat and "delete everything". Deleting removes the rows, not just hides them.
- **Isolation.** Every query filters by user id taken from the token, never from the request body.

Small, safe first step (can be built later, about one day):

1. Keep everything in the browser: save the current chat in `localStorage` on the user's own device, with a "Gespräche auf diesem Gerät" list and a delete button. No server storage, no login, no privacy change beyond a one-line notice.
2. Do not enable it inside the shop dialog (iframe) by default, because storage there can be blocked; show the list only when storage works.
3. Only when the portal login exists, add the server storage above and offer "in meinem Konto speichern" as an opt-in.

## 2. Two audiences: customer and field technician

Today the answers are written for customers: basic checks only, technician work stays out (see "Keep technician steps out of customer advice"). Field technicians, many of them seasonal staff who do not know every device, need the opposite: model details, wiring, service menus, check procedures, parts.

How a mode switch could work:

- A **mode** field ("kunde" or "techniker") next to the existing `brand` field, validated against a whitelist on the server. Default is always "kunde".
- **Technician mode is only available after login** (employee role from the portal token). It must not be selectable by anyone on the public page, because it relaxes the safety rule.
- The server sends a different context block to the agent per mode. Customer mode keeps the current rules. Technician mode asks for technical depth, still without invented values, and marks anything that is not in the manuals.
- Technician mode needs its own knowledge sources (service manuals, installation manuals) and a different set of evaluation cases, including the safety cases, before it goes live.
- The UI shows the active mode as a chip next to the brand chip.
- Open question for the owner: which documents may technicians see, and should technician answers be logged for quality review.
