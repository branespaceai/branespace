# Spatial Web Shell donor provenance

This R&D note records the user-authoritative donor bytes inspected from
`/Users/ivansivak/dev/scratch_pads/brane_js_api_exp2` on 2026-08-19. The
donor has no Git history and its own `SHA256SUMS` is stale, so these hashes
were calculated independently before adaptation. No donor package metadata,
generated output, dependency tree, cache, or editor state is imported.

The complete donor snapshot contained 3,183 files, 399 directories, 7
symlinks, and 108,330,033 file bytes. Its sorted tree-manifest SHA-256 was
`388fae7b8b5267dadddcb1245c3634feef62d8820e6c931f69b29faff9db7394`.
The same manifest was reproduced after the initial audit, confirming that the
read-only inspection did not change the donor.

## Selected source inventory

| SHA-256 | Donor-relative path |
| --- | --- |
| `f5858d765302b53e1927a309674d70a5b127423e38082a4d6a80ab85ae1b8429` | `README.md` |
| `c7d3a6bacd7ed10a8e93687d9f39c8fbe4656e36c945d8b47d9ac1c91c6b6e08` | `docs/KERNEL_INVARIANTS.md` |
| `3c2c5942974462714b15995bcc9ec49aaa88ea2a4a3a19112b22adce9ab72b4f` | `docs/ARCHITECTURE.md` |
| `0f5908f32befa90d607cd908c8fd2cc0d8c02d6617faed0e63c294ff2cc2957c` | `docs/BACKEND_INTEGRATION.md` |
| `cda93e8dd28177a7045b775f3ff00b2afdb80dea4b410d91730d6d68320fe43c` | `docs/PLUGIN_AUTHORING.md` |
| `b7b9e5295e166ba9d8e12017dccff20b6b431f9cd5c7a5003e308cb8df9f86d5` | `docs/DEMO_GUIDE.md` |
| `36d20c9d61ec03bf12745b7f0d74d2251d71fb0a4084f16e292f902ccfdaf4db` | `docs/VALIDATION.md` |
| `f00fdea7533ff9868d7a94fef724ea8c6491c73cc3bdd4ad65a109a522aaec47` | `docs/EVOLUTION_FROM_RAW_PROTOTYPE.md` |
| `8ec9ffe1cea4553b87ca86b7d796be1a599736fa8711212c8373d1cae59c3523` | `src/main.ts` |
| `366b002e545e3a05b4b192e7431898e128e33b33b5bc8a65de5caef6fc1ed772` | `src/kernel/shell.ts` |
| `e982da3aa2e9b8c0cf3652b42c941ecb04cdf06aff24dc9c6135236681045d7b` | `src/kernel/plugin-catalog.ts` |
| `3ae4665db1d77b54ef4bd33b7db1276f686efe83eeda528c08ae1030a5eb0a47` | `src/kernel/plugin-runtime-manager.ts` |
| `6f3aef918eb722a1471c90590e104c1ab5383504716e4b8e2baa10616396de1d` | `src/kernel/view-manager.ts` |
| `22b7e5d1fb871299ac15f3175de315faf96b62251984068053de9ad2cdd6f328` | `src/kernel/lifecycle.ts` |
| `cf7aa704f7caca50372f28f094404ba25421b7cb9d723f55e937af40af15d74a` | `src/kernel/scoped-context.ts` |
| `bee16e3be497e32709b1b794662d48382862e4ca26710192c6e60fb8fd6c48ba` | `src/kernel/state-store.ts` |
| `0d242da018a01aad10b67ea7b6dc191796c56c3fe34734cf2a899a962acab0fa` | `src/kernel/extension-registry.ts` |
| `46e09234b82a8d05980916b0418dbdbe2332a611702417aa66d5402133000f9b` | `src/kernel/presentation-registry.ts` |
| `27570f2bc4ca9df2b13a2c28ba1be17429a9c050a6a208b0fd52b5246240dbde` | `src/kernel/command-registry.ts` |
| `fcab47767d6126311f04b4a14b0f1bfe5356c3b8b829fe9a4135d10c84c1964c` | `src/kernel/model-registry.ts` |
| `f8e700b15ee5bac3cf9b00e6d172f6fbefdc611d203be399ff9aeb2f81896afc` | `src/kernel/host-registry.ts` |
| `b54a275385c814dc5d891865a342ff11e3caacd8fa7e08952b860782445c7611` | `src/hosts/native-host.ts` |
| `b2b4161a34cb3b760e08ae4167364d78025606e05752de1c4c283216dd90ab22` | `src/hosts/sandbox-frame-host.ts` |
| `5789b8713e6c2bc99cc0676a47957c76efc0ed2b15d62d0c04580e15929d2e1b` | `src/system/system-surface.ts` |
| `03eebf179f3fa42b61e2b9bb65ae7da0fb4567883c36be39dfc7b357e7f0d1d8` | `src/sdk/contracts.ts` |
| `cf0cf4e4f20affe210b7737c158146cf9f543b18ef833387faf0cb2297ef0e88` | `src/sdk/validation.ts` |
| `d492e27a5f248fa2f810fcc195f55ab9542583ae73f345c6af083cb4f4c42dcf` | `src/sdk/bridge-protocol.ts` |
| `d03675f92fe8af0cb9ab77091a5517009177aaeb0fd516f2c8277d0be32b7126` | `src/fake-backend/plugin-catalog-data.ts` |
| `91874d566861ec351374c64f7d7e7c81e69c9f84a8afdbc9c4e8836bcd5f28db` | `src/plugins/agentic/plugin.ts` |
| `c82b03981c4d39566d9ac98a53bacd6964ec8127cc121ecbdf69d60827ef8676` | `src/plugins/agentic/workspace-view.ts` |
| `659e6edb0dc49b85c04a962060daaf1ab305d9e07281e485371d2267d4be12f8` | `src/plugins/agentic/conversation-reader.ts` |
| `d149f51f0d489cff4ae148fd56af330343879976f5070ff41f736dffc7be7e10` | `src/plugins/agentic/markdown-renderer.ts` |
| `ce53b74166d5f3c40e6b376b07592a17b932404150157fdf9e6ff7469a383f7a` | `src/plugins/agentic/agentic.css` |
| `db5089b6898c06a7119e9f5617de3159700e01703abee01ae724f7e0648bd7ca` | `src/plugins/spatial/plugin.ts` |
| `be07e2aa196835eebf9d7ad03142da8d4063b6f4a9764064caf27f539cedf88d` | `src/plugins/spatial/spatial-host.ts` |
| `243a5e4a5af73df41c97b9d624ea33c228de33ff3aff2650b1ec6847dbf9c61f` | `src/plugins/spatial/spatial.css` |
| `9c0a0ef78d5d07867a4dd63ad58b2fe9682b6813307baef1c9c02acc26d3487b` | `src/plugins/spatial/v13/atmosphere.ts` |
| `8739d8196811f71790d4a0b9dceae32962aa77a0d1ca9ebe6c79f157bbe5061f` | `src/plugins/spatial/v13/dom-anchor-provider.ts` |
| `478907cd6b099077e8093a07e8ebc2a1af838611c10ea985a3e9cd29066df8e0` | `src/plugins/spatial/v13/model.ts` |
| `54c4d756010a1722a04a9e6034739225dd7617fd52909b673905b4ecae3a7d99` | `src/plugins/spatial/v13/satellite-field.ts` |
| `7fe59e7f04c6f4833f9c33016c194a4b41228a2bdfba0ef9a6471f8d425dd696` | `src/plugins/spatial/v13/spatial-conversation.ts` |
| `587e78bf53df1d5f4cbf56e1ebc0bac1d10f608876da32948e0925aaa2a241ef` | `src/shell-ui/style.css` |
| `edda782546a3b045c2412a63e9729db4e3dcfd33cbebc0b5a97db9c2a979956b` | `tests/kernel-smoke.ts` |
| `c6efbfd360ae40dad9d72e7ab20ec48d1110ca07ed1d60ed3ed2ba9a4b245607` | `package.json` |
| `a8ee85b018605a1dd797ab6e05c881096affedb646ddce9bf2e88c8b7b52293d` | `package-lock.json` |
| `aff7084b4ef7a80192de7500367154dfa69cac9bc8e8d7dea1def2145e151d90` | `tsconfig.json` |

## Compatibility decisions

| Prototype mechanism | Production treatment |
| --- | --- |
| Backend plugin, frontend module, contribution, view, controller, and host identities | Preserve as distinct identities. |
| Descriptor-first discovery | Adapt to a closed, statically bundled Shell catalog; descriptors remain inert until a view opens. |
| Prototype enable/activate state | Replace with Core's discovered/installed/enabled/activated/runtime-loaded projections. |
| Frontend module load/mount/dispose state | Adapt as bounded, memory-only presentation state. It never impersonates backend lifecycle. |
| Broad capability gateway and command callbacks | Replace with exact Core route operations. Keep local UI commands non-effecting. |
| Fake Branes, relations, events, Jobs, Runs, Moves, and traces | Replace with validated, bounded Core projections. |
| Browser model/provider modules | Replace with Core runtime and provider-options projections. |
| Scoped state and LIFO disposal | Preserve for bounded, non-authoritative view state and resource cleanup. |
| Host, extension-outlet, presentation, and decorator registries | Adapt as framework-neutral Shell contribution machinery with deterministic ownership. |
| Native same-realm host | Preserve only for audited bundled first-party modules inside the Shell TCB. |
| Sandbox-frame host and bridge | Development/test only until CSP, origin, transport, bounds, attribution, teardown, and egress guarantees are implemented and tested. |
| Frontend allowlists | Treat only as Shell composition policy, never as Core permission or effect authority. |
| Bearer/presenter authority | Replace with the accepted dual-handoff, closure-owned trusted-host client; never enter contribution contexts. |
| Prototype request IDs | Adapt to operation-specific Core idempotency semantics; preserve ambiguous outcomes and never retry effects automatically. |
| UI cancellation | Adapt as stop-waiting/abort semantics only; it is not evidence that a Core effect stopped. |
| Spatial atmosphere, DOM anchors, satellites, helix/sphere layouts | Preserve as lazy progressive presentation over bounded semantic projections. |
| Fake providers, fake Agentic responses, seeded data, broken module | Development/test fixtures only. |
| Public frontend manifests, arbitrary dynamic loading, marketplace, persistent layouts | Defer behind architecture admission. |
| Runtime packaging | Defer the embedded-versus-separately-pinned artifact choice; neither donor Vite serving nor its package lock is production authority. |

## Baseline evidence

At Core coordinate `2ba28e6e8540750c75cd85ebc9e46f451e238f20`, before
the first Shell edit:

- `npm --prefix shell/web run typecheck`: passed.
- `npm --prefix shell/web run test:interaction`: passed (3 tests).
- donor `npm run typecheck` using its existing dependency environment: passed.

These are R&D baselines, not frontend release qualification.
