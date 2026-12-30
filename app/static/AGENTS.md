# app/static/: the one page

**Belongs here:** one HTML file, one CSS file, one JS file. No build step, framework, CDN or external font.

**Rules for this folder**
- Put all database and model text on the page with `textContent`. Never use `innerHTML`.
- Amounts come from the API response, already decided by the engine. Never calculate one in JavaScript.
- Every POST sends JSON.
- The page only shows and asks. Approve, reject, check, chaos and reset go through the routes in SPEC section 9.

**Read:** SPEC 8 (screen) and the route table in SPEC 9.

**Check:** run the app, open it in two browsers, and look for console errors.
