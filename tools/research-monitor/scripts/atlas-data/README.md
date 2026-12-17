# Research Atlas data

The Atlas groups public research bylines by the city of the credited institution. The matching step runs locally, without sending author names or addresses to a geocoding service.

## Rebuild with the paper catalog

Run the following from `tools/research-monitor` with Node.js 22.13 or newer and the project's dependencies installed. The same build runs in the existing publication workflow.

```sh
npm run build:data
node --import tsx --test tests/atlas*.test.ts
# Optionally query public publication IDs for new unresolved work
ATLAS_REFRESH=1 npm run build:data
```

The address-matching benchmark uses the 2026-12-16 [retained data release](https://github.com/YazhouZhu19/imaging-folio-data/tree/844d345042ac04da645c334ae5590e594c39925d/published) generated on 2026-12-16 at 19:20 UTC. The builder reads the overview produced from the validated archive, then checks the catalog and edition hashes. The release records `atlasSha256` alongside `folioEditionSha256`. Publication verification checks every mapped work against the catalog and validates all institution and city references.

Of 8,354 distinct eligible Folio works, 5,168 have author affiliation strings. Using only that archive, the matcher locates 4,916 works in 1,734 cities across 113 countries and territories. These include 4,894 works represented by Europe PMC records and 22 by arXiv records. Of those, 4,825 have at least one matching address and another 91 depend entirely on institutional evidence. External bylines and newer editions can change these counts. Publication sources differ in affiliation coverage. Treat map counts as counts of identifiable bylines in this edition. They cannot measure each city’s total publication output.

The production build runs the local matcher first, then consults the [publication cache](../atlas-enrichment/README.md) for remaining works, including those with unparseable addresses. A scheduled collection refreshes the cache within a 90-second network budget. Existing data remains available during provider outages. The previous verified release supplies the next cache, with the checked-in seed used on first build. No author names or addresses are sent to metadata providers.

The 2026-12-16 edition with supplementary metadata maps 7,975 of 8,354 works. The 2026-12-17 edition maps 7,988 of 8,381. Of the latter, 3,072 use external metadata. A total of 104 rely solely on institution-based city inference, including 13 of the externally enriched works. Coverage measures the share of works with at least one located credit. It does not measure the accuracy of individual affiliations.

## Match rules and limits

- Join the catalog's `paperIds` to the archive's author records. Keep only creators explicitly credited at the matching affiliation. Work aliases and repeated name strings within a work and institution count once.
- Use address fields, postcodes, country names and codes, US states and Chinese provinces. A missing comma can be restored between a named organization, a city and an explicit country when complete place tokens match the gazetteer. Match whole place names or known variants. For homonyms, check the region when available. A short list of Chinese campus names also resolves homonyms when their city and province occur together in other bylines. Without such evidence, reject ties unless one candidate has at least five times the population of the runner-up in the gazetteer.
- Prefer explicit place information from a byline. Otherwise use an institution location confirmed on the same authorship. Resolve its unique same-name city in the same country within 60 km, or use a same-country gazetteer point within 1 km. Retain the institution coordinates if there is no such match. Same-named mapped cities in one country receive state or province suffixes. Country and territory labels follow the source gazetteer.
- Keep a single named organization per address, favoring named hospitals and universities over departments. Ignore ambiguous composite address lists containing several authors' initials. Strip contact information and omit the raw address strings. Store institution labels and author names separately, with numeric links to their cities and works.
- Distinct labels in a city can refer to the same institution. Identical labels in one city may conflate organizations. An author can have more than one affiliation. Links between cities show shared publications and can reflect dual affiliations. Similar names, missing bylines, location ambiguity and alternate spellings can affect inferred team membership.

## Institution evidence

A second pass checks missing cities against fully normalized organization labels. Names must match in full, with a minimum length of 12 characters and both a recognized organization term and a distinctive word. Only labels assigned to exactly one city in at least three other directly located works from the same edition qualify. Different cities, conflicting regions and unrecognized trailing address fields block the fallback. Duplicate authors, duplicate bylines and aliases of the same work cannot raise the supporting paper count. Inferences never supply evidence for further inferences.

`buildIndex` accepts additional bylines under the same source record ID. Each author supplies a name, a list of affiliation strings and, optionally, an array of structured `located` entries with an organization name and a gazetteer place. Structured locations contribute directly and are excluded from the institutional evidence pool. The output has one group per institution and work. Groups marked `inferred: true` depend entirely on the institutional fallback. Direct evidence takes precedence when both exist.

An optional fifth argument to `buildIndex` accepts a callback for each inferred group. It receives the work ID, label, city, country and sorted supporting work IDs. For the reference edition, all 252 inferred groups had at least three other direct matches for the same organization and city. As a consistency check, withholding one directly mapped work at a time reproduced the observed city for 5,303 of 5,357 eligible organization-work pairs. Multiple campuses and district boundaries can produce disagreement. This check compares the matcher to its own source addresses and cannot establish independent geographic accuracy.

## Refresh the place dictionary

The included `places.tsv` is a compact adaptation of [GeoNames](https://www.geonames.org/), licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The source data was downloaded on 2026-12-17. The 34,296-row dictionary retains the entire cities15000 extract, including places absent from the current edition and candidates sharing a name. Each row gives the territory code and name, place name and ASCII spelling, region code and name, latitude, longitude, population and three-letter country code. The [Stanford, California record](https://www.geonames.org/5398563/stanford.html) supplements the source's population cutoff. Use the included dictionary to reproduce the retained edition.

To refresh the local gazetteer, obtain [cities15000.zip](https://download.geonames.org/export/dump/cities15000.zip), [countryInfo.txt](https://download.geonames.org/export/dump/countryInfo.txt) and [admin1CodesASCII.txt](https://download.geonames.org/export/dump/admin1CodesASCII.txt). Extract the archive and place all three text files in one directory. Use the extracted directory to refresh the dictionary, then rebuild the release.

```sh
node --import tsx --input-type=module -e '
  import { readPlaces, serializePlaces, placeFile } from "./scripts/atlas-places.ts"
  import { writeFileSync } from "node:fs"
  writeFileSync(placeFile, serializePlaces(readPlaces(process.argv[1])))
' /path/to/geonames
npm run build:data
```

GeoNames refreshes its exports regularly. For provenance, the source files for this edition have these SHA-256 digests.

| File                 | SHA-256                                                            |
| -------------------- | ------------------------------------------------------------------ |
| cities15000.txt      | `80162e62f03cb440ecbf40073aef099aa36204b2d979992988d3bc5bbe420d2b` |
| countryInfo.txt      | `79f8f59ea01cbb40438bf1856dd6c2ff201f03f8fc72d0530b2646aaf603ef04` |
| admin1CodesASCII.txt | `ba73af817b69f27cf741a8e5254bb602c5ddcf34e3c085cd71177d6e99d5acb9` |
