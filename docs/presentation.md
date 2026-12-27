# Presentation kit (Part 11)

## 45-second demo video: shot list

Record at 1920×1080 with the server in **precomputed-only mode** (`STM_BUILDS=0`), so nothing depends on live IRSA.

| t | Screen | Voice-over |
|---|---|---|
| 0–5 s | Home page: hero blink animation | "NASA's SPHEREx photographs the entire sky in 102 infrared colours every six months." |
| 5–10 s | Type "Pleiades" → field opens in Blink | "Pick any spot, and the Sky Time Machine lines up every visit, matched by wavelength." |
| 10–17 s | Press 7 ("Why match λ?"), toggle Naive → Matched | "That matters: SPHEREx's filter changes colour across the detector. Compare the wrong wavelengths and every star seems to flicker. Match them and the sky goes still." |
| 17–25 s | Open "Barnard's Star", Difference mode, zoom on the blue/orange pair | "So anything that does change jumps out. This is Barnard's Star moving 10 arcseconds in a year." |
| 25–33 s | Open "Asteroid 433 Eros" in Follow mode | "We can also follow a moving object: the asteroid stays put while the stars stream past." Labels come from NASA JPL. |
| 33–40 s | Click a star in Orion → spectrum with PAH/ice markers | "Click anything to see its infrared spectrum, built from about a hundred exposures." |
| 40–45 s | "Did it move?" game: answer one, then Share link | "And anyone can help sort real finds from glitches. Every view is a shareable link." |

Backup: record the video beforehand and keep it on the laptop **and** online.

## Slides (6)

1. **Problem**: The sky changes (asteroids, comets, nearby stars), but SPHEREx's archive is an enormous collection of
   spectral images that only experts can compare. *How do you let anyone see the sky change?*
2. **The data challenge**: LVF filters, so every pixel sees a different wavelength. Figure:
   `docs/img/lvf_matched_vs_naive.png` (matched vs naive difference). Naive blinking is wrong.
3. **Solution**: The pipeline (TAP → S3 byte-range cutouts → wavelength bins × visits → one stretch → products)
   and the web comparator. Architecture diagram from `docs/architecture.md`.
4. **Unique features**: wavelength-matched blink + naive toggle; time-colour composite; known-object labels
   (JPL SB Ident + Horizons, Gaia); detections confirmed in ≥ 2 detectors; click-for-spectrum; follow mode;
   citizen-science game with reliability-weighted votes.
5. **Demo**: live from cached fields (or the video).
6. **Impact and next steps**: education (LVF intuition), citizen-science triage of unknown movers, roadmap:
   whole-sky HiPS time tiles, MPC cross-check + report export, an ML artifact classifier trained on votes,
   variable-star light curves, Postgres for votes at scale.

## Submission checklist

- [ ] Live site URL (or "runs locally: `make setup && make demo-data && make server`")
- [ ] Repository URL (make it public; check that no secrets or data are committed: `git ls-files | grep -E "\.env$|\.db$|fits"`)
- [ ] Video URL (unlisted YouTube/Vimeo) + local copy
- [ ] Team / roles
- [ ] Data sources: SPHEREx QR2 (doi:10.26131/IRSA652), QR3 (doi:10.26131/IRSA662) via IRSA + AWS Open Data;
      JPL SB Ident and Horizons; ESA Gaia DR3; CDS Sesame and Aladin Lite (2MASS colour HiPS)
- [ ] AI/tools used (if the rules ask): code written with Claude Code (Anthropic) assistance
- [ ] Screenshots: home, blink, difference, time-colour, follow mode, spectrum, game

## Rehearsal rules

* Use cached fields only; set `STM_BUILDS=0`.
* Test the projector resolution (≥ 1280 px wide uses the two-column layout).
* Turn off the onboarding tour beforehand (open each field once, or run `localStorage.setItem('stm.toured','true')`).
