# How the agent reconciled researcher identities and affiliations

The December 12, 2026 local directory covers 804 researcher entries and 1,958 author credits from the 2025 Atlanta and 2026 San Francisco INFORMS Annual Meetings. Of these entries, 776 have credits in both editions. The directory records 424 ORCID iDs and 451 distinct Google Scholar IDs. A verified name variant brings the number of entries displaying a Scholar link to 452. [Coverage totals](../../reports/researcher_directory/summary.json)

## From conference credits to researcher records

The unit of evidence was a printed author credit. Its program snapshot digest, session, presentation position and author position identify the exact author being matched. The agent retained the printed name, affiliation, title, coauthors and source URL. To establish a cross-meeting identity, the review compared the author's own affiliation and looked for an independently corroborated collaborator or a documented collaboration.

The pilot selected 50 of the original 500 cross-meeting researchers before searching for external profiles. It ranked the exact program names by the SHA-256 hash of `informs-profile-pilot-v1/` followed by each name. ORCID coverage rose from 12 to 21. Scholar coverage stayed at 21. All 119 sample credits received an institution ID, resolving 56 printed affiliation forms to 45 institutions. [Pilot sample and coverage](../../reports/researcher_pilot/coverage.json)

The subsequent directory-wide baseline included the pilot's nine new ORCID links. The table uses all 804 entries throughout. [Pinned source release](https://github.com/Lee-jinwoo312/informs-2026-assistant/tree/4b8211c686661eb2c485b2e4c55420851139cae9/data/researchers) · [Directory results](../../reports/researcher_directory/summary.json)

| Measure | After pilot, before directory-wide enrichment | After directory-wide enrichment | After Scholar recheck |
| --- | ---: | ---: | ---: |
| Entries with an ORCID iD | 180 | 424 | 424 |
| Distinct Scholar IDs | 447 | 448 | 451 |
| Entries displaying a Scholar link | 447 | 448 | 452 |
| Entries with ROR IDs for every credited affiliation | 50 | 803 | 803 |

## How the agent decided which links to keep

- **Affiliations.** For each printed affiliation, the agent looked for a unique active Research Organization Registry (ROR) match. Ambiguous campuses required an institutional domain, a named university page or another credit for that researcher. For example, `UNIST` and `Ulsan National Institute of Science and Technology (UNIST)` resolve to the same ROR ID. Across the directory, 478 of 479 printed forms resolve to 216 institutions on 1,956 credits. Yi Zhang's two credits retain *The Optimization Firm* as printed because the employer could be verified but an active ROR ID could not. [UNIST ROR record](https://ror.org/017cjz748) · [Employer team](https://minlp.com/our-team)
- **ORCID.** Names and spelling variants produced candidates. The agent checked a candidate against the author's position on a Crossref or DataCite record, a matching title or DOI, conference collaborators and affiliations, or a corroborated author page linking the iD. For pilot researcher Debojjal Bagchi, the publication author entry, University of Texas at Austin affiliation and collaborator Stephen Boyles tied the registry record to the conference researcher. [ORCID](https://orcid.org/0009-0008-9088-049X) · [Publication](https://doi.org/10.2139/ssrn.7677338) · [Conference credit](https://submissions.mirasmart.com/InformsAnnual2026/Itinerary/PresentationDetail.aspx?evdid=2435)
- **Google Scholar.** Web search supplied candidate URLs. Confirmation required a readable public owner page and independent evidence, such as a named university entry linking the account, a registry linking it to a verified ORCID, or a distinctive credited work alongside the matching institution. The agent checked whether another directory entry already owned the ID. For Shayan Sharifi, the Wayne State lab links his account from his own student entry, and the Scholar publication list contains his optimization paper. [Lab directory](https://hsr-lab.med.wayne.edu/group) · [Publication](https://doi.org/10.1016/j.asoc.2025.113239) · [Scholar](https://scholar.google.com/citations?user=ohb1H9gAAAAJ)

## Why the Scholar follow-up changed four entries

The directory-wide pass recorded zero indexed hits from 355 searches restricted to the Scholar domain. Academic homepages yielded two attributable new addresses. Kevin Wu's profile opened and Kuofu Liu's returned HTTP 404, so the first pass added one account.

For each of the 356 entries still missing a link, the agent ran two searches combining name, affiliation and a full publication or conference title. Those 712 searches and 370 supplementary searches led it to compare university pages, CVs, registries and candidate bibliographies. The agent recorded 1,664 academic-page observations and checked 52 individual Scholar IDs. Some supplementary registry lookups reached public rate limits. [Search and decision counts](../../reports/researcher_directory/summary.json)

| Outcome for the 356 entries | Entries |
| --- | ---: |
| New public accounts (Namhun Kim, Shayan Sharifi and Sean McGarraghy) | 3 |
| Existing account confirmed under a second credited name | 1 |
| Candidates with insufficient evidence of authorship | 185 |
| Candidates with other owners or conflicting identifiers | 52 |
| Published address without a verifiable public owner | 5 |
| No candidate address found in the checked sources | 110 |

Four of the five published addresses in the table returned HTTP 404. The fifth returned HTTP 200 but displayed no verifiable owner.

The name-variant case was *Cristobal Heredia Galleguillos* and *Cristobal Heredia*. Both entries list the University of South Florida and share conference collaborators, including Kaixun Hua and Pedro Chumpitaz. The author's homepage links the same Scholar ID. Both entries now resolve to its existing owner, so this change adds one visible link and zero distinct accounts. The remaining 352 entries retain their search outcomes. [Author homepage](https://cristobalheredia.com/) · [Conference credit](https://submissions.mirasmart.com/InformsAnnual2025/Itinerary/PresentationDetail.aspx?evdid=5741) · [Scholar](https://scholar.google.com/citations?user=2R5veYUAAAAJ)

## What was verified in PostgreSQL

The agent saved source URLs, observation dates and decision evidence, then checked each credit against the frozen program before publishing to the local database. A readback matched the 356 follow-up decisions, the 451 distinct IDs and the 452 entries displaying links. The application checks exercised both a newly connected account and the alternate name. Reapplying the same snapshot wrote zero researchers, credit assignments or profiles. The verified snapshot also contains 11,168 researcher–work pairs and 5,636 distinct DOIs. [Database readback and replay](../../reports/researcher_directory/database.json)
