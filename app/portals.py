"""The 10 portals Bidwise covers: how jobs arrive from each, where to sign up, and what a good profile looks like there.
Length limits are kept deliberately conservative so text fits wherever it's pasted."""

PORTALS = {
    # ------------------------------------------------ big names
    "upwork": {"name": "Upwork", "tier": "big", "url": "https://www.upwork.com", "signup": "https://www.upwork.com/nx/signup/?dest=home",
               "jobs": "alerts", "jobs_note": "Saved searches send email alerts. Official API needs an approved app (apply later).",
               "style": "Client-first and specific. Title names the outcome you deliver, overview opens with the client's problem, then proof, then how you work.",
               "limits": {"headline": 70, "overview": 3000, "skills": 15}},
    "fiverr": {"name": "Fiverr", "tier": "big", "url": "https://www.fiverr.com", "signup": "https://www.fiverr.com/join",
               "jobs": "inbound", "jobs_note": "Buyers come to your gigs; Buyer Requests are limited. Bidwise drafts gigs, not bids.",
               "style": "Sell a packaged service ('I will build...'), with three clear tiers and fixed deliverables.",
               "limits": {"headline": 80, "overview": 1200, "skills": 5}},
    "linkedin": {"name": "LinkedIn", "tier": "big", "url": "https://www.linkedin.com", "signup": "https://www.linkedin.com/services/",
                 "jobs": "alerts", "jobs_note": "Job alerts (filter Contract, Remote) and Service Page requests arrive by email.",
                 "style": "Professional but human. Headline = role + niche + proof. About section in first person, short paragraphs.",
                 "limits": {"headline": 220, "overview": 2600, "skills": 10}},
    "freelancer": {"name": "Freelancer.com", "tier": "big", "url": "https://www.freelancer.com", "signup": "https://www.freelancer.com/signup",
                   "jobs": "api", "jobs_note": "Public projects API: Bidwise searches it directly with your keywords.",
                   "style": "Bids are short and direct; profile stresses reliability, speed and clear pricing.",
                   "limits": {"headline": 50, "overview": 3000, "skills": 20}},
    "toptal": {"name": "Toptal", "tier": "big", "url": "https://www.toptal.com", "signup": "https://www.toptal.com/talent/apply",
               "jobs": "matched", "jobs_note": "Screened network: you apply once, then they match you to clients. No job board.",
               "style": "Senior and precise: depth of engineering, measurable impact, ownership.",
               "limits": {"headline": 80, "overview": 2000, "skills": 15}},
    # ------------------------------------------------ niche
    "contra": {"name": "Contra", "tier": "niche", "url": "https://contra.com", "signup": "https://contra.com/sign-up",
               "jobs": "alerts", "jobs_note": "Commission-free. Opportunity notifications by email; portfolio projects matter most.",
               "style": "Portfolio-led and modern. Short bio, strong project cards with outcomes and visuals.",
               "limits": {"headline": 60, "overview": 1000, "skills": 10}},
    "braintrust": {"name": "Braintrust", "tier": "niche", "url": "https://www.usebraintrust.com", "signup": "https://app.usebraintrust.com/onboarding/",
                   "jobs": "alerts", "jobs_note": "Vetted tech contracts; job match emails after approval.",
                   "style": "Enterprise-ready: stack, scale, and the business result of each project.",
                   "limits": {"headline": 80, "overview": 2000, "skills": 15}},
    "arc": {"name": "Arc.dev", "tier": "niche", "url": "https://arc.dev", "signup": "https://arc.dev/developers",
            "jobs": "alerts", "jobs_note": "Remote roles and contracts; HireAI matches and email alerts after vetting.",
            "style": "Developer profile: tech stack first, then shipped projects with your role in each.",
            "limits": {"headline": 80, "overview": 2000, "skills": 15}},
    "wellfound": {"name": "Wellfound", "tier": "niche", "url": "https://wellfound.com", "signup": "https://wellfound.com/join",
                  "jobs": "alerts", "jobs_note": "Startup roles (filter Contract). Job alert emails.",
                  "style": "Startup energy: builder who ships fast, owns outcomes, comfortable with ambiguity.",
                  "limits": {"headline": 80, "overview": 1500, "skills": 10}},
    "gunio": {"name": "Gun.io", "tier": "niche", "url": "https://gun.io", "signup": "https://app.gun.io/sign-up",
              "jobs": "matched", "jobs_note": "Vetted network of freelance developers; they send matched gigs.",
              "style": "Experienced engineer: concise, credible, specific about the systems built.",
              "limits": {"headline": 80, "overview": 2000, "skills": 15}},
}

SOURCES = {**{k: v["name"] for k, v in PORTALS.items()}, "manual": "Added by hand", "email": "Email alert", "other": "Other"}
