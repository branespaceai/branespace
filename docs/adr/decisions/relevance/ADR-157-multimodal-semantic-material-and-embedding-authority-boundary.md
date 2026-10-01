# ADR-157: Multimodal Semantic Material And Embedding Authority Boundary

Date: 2026-09-04

## Status

Accepted

Amended by ADR-161 on 2026-09-30 for verified multimodal semantic compatibility
across releases; exact current runtime and separate multimodal grants remain required.

In-place amended on 2026-09-23 after the owner requested capability-driven
image indexing with the existing text-only behavior preserved.

Accepted on 2026-09-04 after the owner required image-bearing branes to
participate in relevance through standard plugin rails without forcing one
data location, vector store, or relevance algorithm.

Amends: ADR-004, ADR-079, ADR-121, ADR-140, ADR-155

Builds on ADR-008, ADR-012, ADR-013, ADR-016, ADR-023, ADR-040, ADR-065,
ADR-097, ADR-117, ADR-118, ADR-128, ADR-136, ADR-148, ADR-150, ADR-152, ADR-154, and ADR-156.

## Context

ADR-156 leaves media materialization open; `model.embed.v1` is text-only,
ADR-140 enriches text rankings with thumbnails, and ADR-155 defers image-only discovery.
Image artifacts, scans and shared media need retrieval beside canonical authority.
Storage selection grants no decoding, model use or downstream disclosure.

Widening the text contract would reinterpret existing grants and vector spaces.
Raw plugin vectors cannot prove source provenance or comparability. These concrete
consumers satisfy the admission gate: material custody, authority, vector identity,
deletion, and presentation cross durable plugin and provider boundaries.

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

- `text`: exact bounded canonical text selection and representation recipe.
- `raster_image`: exact immutable image content/version and representation recipe.
- `raster_region`: raster-image material plus a bounded intrinsic-pixel rectangle.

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

Provider-declared model options govern input modalities and retrieval alignment.
Raster projection requires the exact selected space to support both text-to-text
and text-to-raster retrieval. Text-only models select text facets without image
calls. Invalid evidence, denied authority, and failed or uncertain calls remain
explicit failures; none proves that the model simply lacks image support.

Projection use has a separate `model.embed.multimodal.projection_scope.v1` grant
and `model.embed.multimodal.projection_binding.v1` binding, conjunctive with source
and maintenance grants and each current parent operation. It seals caller/release,
provider/release, model, space, modalities, purposes, and connection identity.
It reinterprets neither the operation-specific multimodal scope nor text grants.
Space or material-declaration changes create new generations, never relabel vectors.
Providers own metadata/preprocessing; relevance plugins own indexing/ranking;
source adapters own bounded canonical materialization; Shells project these facts.
Text queries use query preprocessing in the exact image/document aligned space.
The separate `kernel.model.embedding.multimodal.*` facts persist no input bytes.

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

Semantic changes create a new space and generation. Under ADR-161, a historical
multimodal descriptor may remain exact only when successful activation provenance
and both immutable stages verify, and substituting only its verified artifact leaf
into the current descriptor reconstructs its digest. Every other leaf, including
modalities, alignment and purpose-specific preprocessing, must agree. Text proof
never authorizes multimodal use. Current bindings and grants remain separate.
Vectors are never relabeled. ANN changes may rebuild from exact same-space vectors
without re-embedding, but require a new index generation and unchanged score semantics.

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
- **Plugin-contributed vectors.** Floats prove neither source, model, preprocessing, alignment, authority, freshness nor freedom from poisoning.
- **Host-copy remote images.** Shared authorities compute beside their corpus; ADR-154 forbids a local record mirror.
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

Costs include the additive contract/facade, separate grants and spaces, bounded
materialization, provider conformance, generation lifecycle, provenance, and deletion
fences. Other media and Agent-context disclosure remain future decisions.
