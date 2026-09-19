# ADR-157: Multimodal Semantic Material And Embedding Authority Boundary

Date: 2026-09-04

## Status

Accepted

Accepted on 2026-09-04 after the owner required image-bearing branes to
participate in relevance through standard plugin rails without forcing one
data location, vector store, or relevance algorithm.

Amends: ADR-004, ADR-079, ADR-121, ADR-140, ADR-155

Builds on ADR-008, ADR-012, ADR-013, ADR-016, ADR-023, ADR-040, ADR-065,
ADR-097, ADR-117, ADR-118, ADR-128, ADR-136, ADR-148, ADR-150, ADR-152, ADR-154, and ADR-156.

## Context

ADR-156 admits authority-affine relevance over exact semantic facets, but
deliberately does not define media materialization or multimodal embedding.
The existing `model.embed.v1` contract accepts text only. ADR-140 may show a
safe raster thumbnail only after a text-and-identity result has already been
ranked, while ADR-155 expressly defers image-only semantic discovery.

That leaves a concrete product gap. An ERP plugin may relate a product brane
to an image artifact, a local application may own a scanned document, and a
remote CRM or ERP may keep shared media beside a LAN or cloud database. Those
exact versions must be able to contribute semantic facets without downloading
and re-embedding a shared corpus on every client. Conversely, a storage-mode
selection cannot silently authorize media decoding, background model use, or
disclosure to another provider.

Widening the existing text contract would let an old grant authorize a new
content class and would make historical vector spaces ambiguous. Accepting raw
plugin vectors would lose production provenance and permit incomparable or
poisoned values to enter a shared projection. The admission gate is met because
local artifacts, remote-authoritative application records, embedding providers,
and the relevance federation are concrete consumers, while material custody,
model authority, vector identity, deletion, and presentation cross durable
plugin and provider boundaries.

## Decision

Branespace admits exact **text-and-raster semantic material** and one additive
multimodal embedding contract. Semantic material is a bounded, versioned input
to a replaceable relevance projection. It is not a new canonical object,
vector, relation, model prompt, public attachment, or presentation grant.

`model.embed.v1`, `model.embed.vector_space.v1`, their request, response,
binding, authority scope, facts, grants, plugin facade, and text-only meaning
remain immutable. No existing vector, provider claim, preset, default, or
permission is reinterpreted as multimodal.

### Semantic Facets And Material

An ADR-156 `semantic_facets` declaration may select one closed material kind:

```text
text
  exact bounded canonical text selection and representation recipe

raster_image
  exact immutable image content/version and representation recipe

raster_region
  raster_image material plus one bounded intrinsic-pixel rectangle
```

Every facet has one plugin-owned stable `facet_id`, exact eligible target
brane/version pattern, material kind and selector, versioned representation
recipe, presentable parent/source lineage, and inherited authority, privacy,
and custody. Whole-image and region facets have distinct ids. A region uses
positive integer coordinates inside the proved intrinsic dimensions; it is not
a crop supplied by the browser or provider.

A material instance seals the exact selected target and version, source
authority coordinate, facet declaration and digest, content or representation
digest, media type where applicable, recipe id, and region where applicable.
It contains no path, URL, credential, bearer, database locator, mutable plugin
row, provider choice, vector, or display text. It is a derived operation or
projection value and never becomes a brane merely because it is embedded.

Text extracted from an image, including OCR or a caption, is separate `text`
material with exact derivation and recipe provenance. It never proves that the
image itself was embedded, and a generated caption may not silently replace
the source image facet. Audio, video, point clouds, arbitrary tensors, live
device streams, executable documents, and provider-defined material variants
remain unadmitted.

Source plugins declare domain meaning and selectors; they do not submit
arbitrary material instances or vectors. Host-local projectors materialize
only current canonical selections. Authority-local relevance providers may
materialize only the facets owned by their exact selected authority and must
return their exact version, digest, recipe, and watermark provenance through
ADR-156. Remote media without an already-admitted immutable version and digest
is ineligible; this decision creates no remote artifact store.

### Additive Multimodal Embedding Contract

`ai.branespace.core.models` stewards one additional ADR-117 package under the
existing high-risk capability family:

```text
capability        model.embed
contract          model.embed.multimodal.v1
semantic profile  model.embed.semantics.multimodal.v1
request schema    model.embed.request.multimodal.v1
response schema   model.embed.response.multimodal.v1
vector space      model.embed.multimodal.vector_space.v1
binding           model.embed.multimodal.binding.v1
authority scope   model.embed.multimodal.authority_scope.v1
```

The closed request carries an exact selected model, one purpose from
`retrieval_query` or `retrieval_document`, and a bounded ordered batch of
tagged `text` or `raster_image` input blocks. Text is bounded UTF-8. Raster
input carries bounded content bytes, exact media type and SHA-256 digest, and
host-verified intrinsic dimensions. It carries no source brane, authority
coordinate, path, URL, content-object handle, secret, or provider override;
source provenance remains in the host operation seal.

The response returns exactly one finite vector per input in order and one exact
multimodal vector-space value. The contract package fixes input count, decoded
text, encoded bytes, pixel area, dimensions, vector count, vector dimensions,
and aggregate-work bounds. Animated or multi-page input follows one explicit
representation recipe or is rejected; a provider may not choose a frame or
page differently without changing that recipe and therefore the vector space.

An external production provider imports only the new exact facade leaf:

```text
branespace.plugin_api.contracts.models.embed_multimodal_v1
```

It aliases the canonical identities, contract values, validators, vector-space
value, and literal bounds. It exposes no materializer, content/object reader,
registry, provider selector, authority sealer, connection, secret, index,
database, generic invoker, or service locator. This is the only amendment to
ADR-004's plugin-author import surface made here. ADR-118's existing exact
`model.embed` provider-artifact and sidecar rules apply without widening their
meaning.

### Exact Aligned Vector Spaces

The multimodal vector-space digest commits at least:

```text
provider and provider-plugin identity
scoped provider-artifact digest
model id and strongest honest model revision
dimensions, encoding, normalization, and distance semantics
closed aligned modality set and allowed query/document pairings
purpose- and modality-specific preprocessing recipe ids
decoder, orientation, color, alpha, animation, crop, resize, and pooling rules
```

For text-to-image retrieval the exact space must declare text-query and
raster-document alignment. Equal dimensions, model branding, distance name,
or alleged compatibility is insufficient. Vectors with different space
digests are never compared, stored in one generation, or merged by raw score.
ADR-156 may fuse their ordinal ranks while retaining each original space.

Changing any committed rule creates a new vector space and projection
generation. Existing vectors remain historical projection data until retired;
they are never relabeled. An ANN algorithm or parameter change may rebuild an
index from retained exact same-space vectors without re-embedding, but it
creates a new index generation and cannot change score semantics.

### Materialization, Custody, And Egress

The semantic projection follows ADR-156's effective relevance route, not an
inference from storage settings:

- a `host_local_projection` reads exact material through the selected
  canonical authority's already-admitted bounded content operation, verifies
  version and digest, enforces decode and work budgets, and invokes an exact
  selected embedding provider;
- an `authority_local_provider` resolves and embeds material beside its own
  local, LAN, or cloud authority and returns only relevance claims and
  provenance; Core neither downloads its corpus nor requires its private
  vectors; and
- `not_participating` performs no materialization or embedding.

A remote-authoritative source may be host-materialized only when a separate
exact content-read contract and grant authorize those bytes to cross that
boundary. No semantic declaration, connection, storage-mode selection, query,
or missing local provider creates an implicit download or fallback.

Before host materialization, Core revalidates the exact facet, authority mode,
source version, content digest, caller purpose, privacy scope, route, recipient,
provider runtime, model, vector space, connection, and grants. It repeats
currentness validation before vector publication. The model provider receives
only the bounded material block and expiring invocation context, not access to
the source authority.

The new multimodal scope binds the exact caller, provider/plugin/artifact,
model, vector-space digest, permitted input modalities and purpose, egress
class, connection type, and operation recipient. It is conjunctive with any
ADR-156 corpus, query-material, or authority-route grant. An ordinary
`model.embed.authority_scope.v1` grant, model-inference grant,
image-generation grant, relevance-query grant, or data connection never
substitutes for it.

Local processing still requires an exact grant and honest `local_process` or
`local_network` classification. External raster or text transmission is
content egress and requires explicit destination-scoped authority. A query
vector is sensitive derived material under ADR-156. Provider-side disclosure
from an authority-local projector to a second model service is a separately
declared downstream egress; proximity to the canonical database does not make
it local or authorized.

Installing, activating, or opening a plugin performs no decode, model call,
backfill, or upload. Corpus-wide and background embedding requires the exact
selected projection authority and durable recoverable job or authority-owned
equivalent from ADR-156; a one-operation model grant alone never authorizes a
crawl. ADR-128 embedding-target presets continue to select only exact
`model.embed.v1` intent and provide no multimodal target or default.

### Projection, Currentness, And Deletion

Every retained vector and index label is private rebuildable projection state
bound to the exact material, target version, facet, recipe, vector space,
privacy partition, authority, and projection generation. The projection may
retain exact vectors separately from an ANN accelerator so a corrupt or
retuned graph can rebuild without model egress. Neither representation is
canonical truth or a public plugin write surface.

Replacement creates a new material coordinate; it never mutates the vector of
an old version. A relation-only change may reuse identical exact material in
the same space, but result lineage and authorization are revalidated against
the current relation. Tombstone, permission loss, plugin disablement, authority
switch, declaration drift, or content mismatch makes the material immediately
ineligible even when physical index cleanup lags. Providers filter before
release and Core revalidates every federated claim. Cleanup is idempotent and
observable but makes no forensic-erasure claim.

Embedding intent and outcome facts remain metadata-only. Material bytes,
decoded pixels, extracted text, vectors, thumbnails, private locators, and
provider diagnostics never enter events, grants, logs, errors, telemetry, or
public relevance projections.

### Presentation And Consumer Boundary

A relevance claim names exact target and presentable-source lineage but grants
no content read. The trusted Shell must re-read the exact current source
through its existing authorized presentation or artifact surface. A validated
region may guide a bounded presentation after the same version and digest are
proved; it supplies no path, URL, bytes, or broader crop authority.

ADR-140's existing text-ranked thumbnail enrichment remains unchanged for its
v1/v2 contracts. Its and ADR-155's deferral of image-only candidate discovery
is amended only for ADR-156 relevance claims backed by the exact material and
authority rules here. No old spatial contract accepts raster input or changes
meaning.

Presentation does not disclose material to an Agent. Adding any relevance
claim, image, OCR, caption, or vector-derived result to model context requires
a separately admitted purpose-specific selection, disclosure, egress, and
provenance contract.

### Explicit Non-Goals

This decision does not mandate an embedding model, HNSW, vector database,
chunker, cropper, OCR engine, captioner, raster codec, cloud, LAN protocol,
remote schema, benchmark, or federation algorithm. It admits no universal
vector space, raw-vector ingestion from source plugins, model-generated source
truth, automatic remote mirror, storage-mode-derived permission, cross-plugin
database access, public content URL, frontend decoding authority, or durable
similarity relation.

## Alternatives Considered

- **Widen `model.embed.v1` in place.** Rejected because historical contracts,
  grants, providers, presets, and vector-space identities are text-only.
- **Allow plugins to contribute vectors directly.** Rejected because a float
  array does not prove source version, model, preprocessing, alignment,
  authorization, freshness, or freedom from poisoning.
- **Copy every remote image into a host index.** Rejected because shared
  authorities should compute beside their corpus and ADR-154 forbids a local
  record mirror.
- **Require one universal text-image model.** Rejected because independent
  authorities and specialist domains may require different spaces or
  non-vector relevance, whose raw scores are not comparable.
- **Use OCR or captions instead of image embeddings.** Rejected as the general
  boundary because derived text can omit visually important meaning and cannot
  honestly claim that image material was embedded.

## Consequences

Plugins can make exact images and regions semantically discoverable while
retaining domain meaning and canonical data location. The common path gains
host-managed multimodal embedding, while remote and exotic providers retain
ADR-156's authority-local and non-vector options.

The cost is one additive model contract and plugin facade, separate grants and
vector spaces, bounded media materialization, multimodal provider conformance,
projection-generation lifecycle, and strict provenance and deletion fencing.
Other media modalities and Agent-context disclosure remain future decisions.
