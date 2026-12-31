# Why can the effect-size interval exclude 0 when the test says p = 0.115? (post-hoc check)

Delta (Cliff's delta) runs from -1 to +1; 0 means neither arm tends to die more. Both numbers below were recomputed with the frozen code and match the sealed report: reflect vs none p = 0.1153, delta -0.26, interval -0.51 to -0.15.

## In plain words

The interval is built in two steps: find how far the death rates can be slid before the test rejects the slide, then convert the two end slides into delta. A slide of exactly 0 is accepted (that is the p = 0.115) and any slide above 0 is rejected, so the top of the range is exactly 0. The search only gets close, and stopped at -8.8e-06. That hair matters because 8 of the 24 no-notes readers are tied at zero deaths (plus a few other ties): sliding them by any amount, however small, breaks all the ties at once, and delta jumps from 0 to -0.15. So the upper end of -0.15 is an artifact; the interval should read **-0.52 to 0.00**, which includes 0 and agrees with the test. **A smaller version of this affects the reflect vs lmgame "clear null":** the search stopped just short of the real lower edge, and at the real edge delta is -0.415, below the -0.4 line, not -0.396 above it. The frozen procedure itself says "yes" every time (also with 20 other random seeds), because its search never lands exactly on the edge; but treat the call as **fragile**: it turns on that one point, where p is a borderline 0.0547.

## Reflect vs none: the numbers

- Slide (shift) interval, full precision: `-0.026304800749380824` to `-8.820931672490662e-06`.
- Delta for a slide of 0: +0/576 = +0.00000. For -1e-12: -84/576 = -0.14583. For +1e-12: +84/576 = +0.14583. For the interval's top: -84/576 = -0.14583.
- The jump of 84/576 is the sum of squared tie-group sizes in the no-notes arm (64 of it from the zeros: 8 x 8).
- Test p-value (4000 shuffles, as the interval search uses) at slide 0: 0.1112; at -1e-9: 0.6763; at +1e-9: 0.0077. Below 0.05 means rejected.
- Lower end, same check: exact edge -1/38 (p there 0.0556 with every split counted, so accepted), delta -302/576 = -0.52431 against -294/576 = -0.51042 reported.
- Readers with zero deaths: none 8, reflect 13, lmgame 11 (of 24 each).

## Reflect vs lmgame: is the "clear null" call solid?

The sealed report calls it a clear null because the lower end of the interval is above -0.4 (that is, -230.4/576).

- Shift interval, full precision: `-0.02379807692307693` to `0.0`. The top is exactly 0 because the search starts there (at 0.0), so the upper end has no jump.
- Reported lower end of delta: -228/576 = -0.39583. It clears the line by 0.00417.
- Exact edge of the accepted slides: -1/42 = -0.0238095238. The search stopped at -0.0237980769, just inside it (its step size is 3.1e-05).
- Delta just outside the edge: -250/576 = -0.43403; exactly at it: -239/576 = -0.41493; just inside it: -228/576 = -0.39583.
- Is the edge itself accepted? p with every possible split counted: **0.0547** at the edge (accepted, barely); 0.0397 just outside; 0.0756 just inside. With 100000 random shuffles at the edge: 0.0545.
- The frozen search with 20 other random seeds (exploratory) gave -228/576 every time.
- This is a step of 11/576 at a tie point, far smaller than the 84/576 jump above, but the margin to the -0.4 line is only 2.4/576.
- So the edge belongs to the interval, its delta is -0.415, and the frozen rule "lower bound above -0.4" is not met there. The sealed report stands as what the frozen code printed; this is a post-hoc finding about that code.
