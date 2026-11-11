# Expense Tracker: Brief

Personal income and expense logging web app, served over Tailscale.

Status: brief only. Implementation not started. Plan first, then wait for approval before building.

## Requirements

1. Add income and expense entries manually.
2. Upload a photo of a receipt, read it with Gemini through the Antigravity CLI (`agy`), and create income/expense entries from the result.
3. Read 2 of the owner's email accounts. For each incoming email, decide whether it is a receipt. If it is and it is not a duplicate, create an entry.
4. Read the owner's phone notifications. For each notification from an allow-listed app, decide whether it is a receipt. If it is and it is not a duplicate, create an entry.
5. Read new pictures in phone albums the owner allows (for example Screenshots). For each picture that could be a slip, decide whether it is a payment slip or receipt. If it is and it is not a duplicate, create an entry that waits in Review.
6. Treat every K PLUS movement as one entry however many sources report it (app notification, "KBank Live" LINE
   message, bank mail, slip picture, shop receipt mail). Each source can be hours late. An expense with no bank mail
   after a wait is a card payment and its note says so.

## Duplicate rule (items 3 and 4)

An item is a duplicate when the transfer date, amount, and transaction number all match an existing entry.

## Deployment

- Runs continuously on the server `thyme@192.168.1.10` (LAN address, confirmed by owner).
- Do not connect to the server until the owner approves the build plan.

## Open questions

- Phone notifications: Android can use NotificationListenerService. iOS does not allow reading other apps' notifications.
- Email: OAuth read-only scopes are needed for both accounts. The second account is not yet identified.
- Financial data is sensitive: decide storage location and access control over Tailscale.
- Server OS and process manager (systemd or Docker) are not yet confirmed.
