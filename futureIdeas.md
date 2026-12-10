# Future ideas

- **AI assistant:** chat about concerts and possible releases.
- **Calendar integration:** help with scheduling and finding possible concerts, including driving or flying to them.
- **News and social media tracking:** pull from news or social media sources and track artists based on headlines or promotions, possibly with a map similar to the concerts map.
- **Handwritten text:** replace all text with handwritten text.
- **Instant artist info:** when a new artist or user joins, fill in their artist information immediately instead of waiting for the daily ingest. New follows currently look empty for up to a day (artists already in the database show right away). High priority, since it's a new user's first impression.
- **No duplicate fetches:** fix the daily ingest so duplicate rows aren't fetched.
- **Update times:** show when information was last updated and when the next update will be, so users can tell whether "no concerts" means none exist or nothing has been fetched yet.

## Pain points

- **Password reset:** there is none, so anyone who forgets their password loses their account, follows and groups.
- **Notifications:** users only learn about a new show or release by visiting.
- **Typing a location:** location only works through the browser's prompt, so users who decline it or want concerts near another city can't enter one. The button is also tucked away on the "All shows and filters" page.

## Usability

- **Release list:** the Releases tab is only the TV, which shows 4 stories per channel. Add a plain list of upcoming releases, like the one Concerts has.
- **Animation speed:** switching tours forces a 1.5 second bus animation, and opening an artist or group waits about half a second. Maybe slow the animations down? Play with it.
- **Bulk adding artists (important):** adding is one search at a time, so someone with 30 favorites will likely give up early. Importing a list would help, if a source's terms allow it.
- **Calendar subscription:** the calendar is download-only, so new or rescheduled shows never reach the user's calendar. A subscribable link is much simpler than full calendar integration.

## Trust

- **Concert coverage:** it's thin. JamBase's free plan is capped and Ticketmaster is still waiting on approval.



## OTHER
To get clean input frmo news sources could I use embeddings to find things that are actually related?

view concerts by stadium, or some way to input what venues you prefer / are more likely to go to for a concert.

## SECURITY
RLS for each Row

Metrics and error logging

Right now location cords are stored in the db - is there a way to make this safer? can we hash and salt locations like passwords?
