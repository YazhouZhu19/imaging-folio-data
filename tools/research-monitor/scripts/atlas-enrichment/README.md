# Research Atlas affiliation cache

This seed contains publication-level affiliation evidence from [OpenAlex](https://help.openalex.org/data/works/attributes/) and [Crossref](https://www.crossref.org/documentation/retrieve-metadata/rest-api/access-and-authentication/). The release build uses it for papers still unresolved after local address matching. Original archives stay unchanged.

From `tools/research-monitor`, run the following to refresh the seed for papers without indexed addresses. Use `ATLAS_REFRESH=1 npm run build:data` for the full unresolved set.

```sh
node --import tsx scripts/atlas-enrich.ts ../../published/data
```

Pass a second path to refresh a separate cache. The script reads and atomically replaces that file. The default network budget is 90 seconds. `ATLAS_ENRICH_SECONDS` accepts 0 to 300 seconds. A cold build may need several runs. Requests are sequential, limited to 15 seconds each, and stop for a provider after an HTTP or network failure. Existing results remain usable, and incomplete institution lookups resume on the next run. Empty work matches are eligible for a repeat query after seven days.

The key is the Folio work ID. Ordinary DOI matches require an exact normalized DOI. For preprints, the script tries the arXiv DOI first. It can also match a unique OpenAlex work by its exact arXiv, PubMed or PubMed Central ID, recorded as `via`. The DOI on such a record can represent a later publication. The resulting byline can differ from the preprint. The builder checks the identifier type and requires overlap with an original author name token for alternate identifiers. Only explicit per-author affiliation strings qualify. Institutional matches require the same institution ID both on that affiliation and on the authorship. OpenAlex's institution coordinates may describe a headquarters or city centre. Affiliation parsing and institution disambiguation can be incomplete or erroneous.

Use `readEnrichment(path?)` from `../atlas-enrich.ts` to read either version. Schema 2 stores each distinct address once in `affiliations`. The elements of a credit are the public author name, address index and optional OpenAlex institution ID. The `places` dictionary links validated institution IDs to geographies. The cache contains no full-text documents or personal contact fields.
