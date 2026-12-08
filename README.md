# RESILIENCE Agentic Solutions

<p align="center">
  <img src="assets/github-banner.png" alt="RESILIENCE Agentic Solutions" width="100%">
</p>

I'm David Billiot, founder of RESILIENCE Agentic Solutions, a small practice that builds full-stack software, AI automation, and security reviews for clients. In open source I send small, well-tested fixes to projects I did not write: bug fixes, tests, and documentation, with contributions merged into projects in GPU computing, AI tooling, and developer infrastructure.

Open to remote contract work and engineering roles. Based in the United States, working with clients worldwide.

[info@we-are-resilience.com](mailto:info@we-are-resilience.com) · [we-are-resilience.com](https://we-are-resilience.com) · [Open-source record](https://we-are-resilience.com/open-source) · [LinkedIn](https://www.linkedin.com/in/david-billiot-b4a811443/)

## How I work

- **Every change ships with tests.** For a bug fix, the new test fails on the old code and passes on the fix. When a change adds tests, I break each covered branch in turn and confirm the test catches it, and I put that evidence in the pull request.
- **Small, scoped changes.** One issue, one pull request, matching the project's own conventions, contributing guide, and review process.
- **Clear evidence in every PR.** The description says what was wrong, what changed, and exactly how it was tested, so a maintainer can review it quickly.
- **Written up.** Selected changes have a short case study covering the problem, the fix, and how it was tested.

## Selected case studies

- [Testing calibration helpers in NVIDIA cudaq-pulse](writeups/cudaq-pulse-152.md): known-value tests, with each branch broken in turn to prove the tests can fail.
- [Pre-genesis attester duties in ChainSafe Lodestar](writeups/lodestar-10383.md): an Ethereum consensus client fix, shipped in v2.0.0.
- [ReAct agent on truncated output in NVIDIA NeMo Agent Toolkit](writeups/nemo-agent-toolkit-2519.md): raise on a cut-off model reply instead of acting on it.

## What I build for clients

- **Software and SaaS:** Full-stack applications on Next.js, React, and Supabase/PostgreSQL, from the interface through the API, with tests and CI.
- **AI agents and automation:** Agents for support, bookings, and other repeated operational work, built on commercial models and the Model Context Protocol.
- **Security reviews:** Reviews of sites, software, and agents already live. Testing starts only after the scope is signed.
- **Payments and cloud:** Stripe Billing and Stripe Apps; Vercel, Cloudflare Workers, and Docker.
- **GPU and infrastructure tooling:** Contributions to Kubernetes GPU operators and GPU data libraries (documentation, build tooling, tests, and fixes).
- **Rust and Ethereum/Solana tooling:** Contributions to an Ethereum consensus client and to Rust projects, plus private Rust and Solana work.

## Tech stack

| Area | Technologies |
| --- | --- |
| **Languages** | <img src="https://cdn.simpleicons.org/typescript/7d8590" width="14" height="14" alt="TypeScript">&#8288;&nbsp;TypeScript · <img src="https://cdn.simpleicons.org/javascript/7d8590" width="14" height="14" alt="JavaScript">&#8288;&nbsp;JavaScript · <img src="https://cdn.simpleicons.org/python/7d8590" width="14" height="14" alt="Python">&#8288;&nbsp;Python · <img src="https://cdn.simpleicons.org/go/7d8590" width="14" height="14" alt="Go">&#8288;&nbsp;Go · <img src="https://cdn.simpleicons.org/rust/7d8590" width="14" height="14" alt="Rust">&#8288;&nbsp;Rust<br><img src="https://cdn.simpleicons.org/postgresql/7d8590" width="14" height="14" alt="SQL / PL/pgSQL">&#8288;&nbsp;SQL / PL/pgSQL · <img src="https://cdn.simpleicons.org/gnubash/7d8590" width="14" height="14" alt="Bash">&#8288;&nbsp;Bash · <img src="https://cdn.simpleicons.org/css/7d8590" width="14" height="14" alt="CSS">&#8288;&nbsp;CSS |
| **Frontend** | <img src="https://cdn.simpleicons.org/nextdotjs/7d8590" width="14" height="14" alt="Next.js">&#8288;&nbsp;Next.js (App Router) · <img src="https://cdn.simpleicons.org/react/7d8590" width="14" height="14" alt="React">&#8288;&nbsp;React · <img src="https://cdn.simpleicons.org/tailwindcss/7d8590" width="14" height="14" alt="Tailwind CSS">&#8288;&nbsp;Tailwind CSS<br><img src="https://cdn.simpleicons.org/radixui/7d8590" width="14" height="14" alt="Radix UI / shadcn">&#8288;&nbsp;Radix UI / shadcn · Motion · StyleX · Lexical · TipTap |
| **Backend & data** | <img src="https://cdn.simpleicons.org/supabase/7d8590" width="14" height="14" alt="Supabase">&#8288;&nbsp;Supabase (Postgres, Auth, RLS) · <img src="https://cdn.simpleicons.org/postgresql/7d8590" width="14" height="14" alt="PostgreSQL">&#8288;&nbsp;PostgreSQL<br><img src="https://cdn.simpleicons.org/drizzle/7d8590" width="14" height="14" alt="Drizzle ORM">&#8288;&nbsp;Drizzle ORM · <img src="https://cdn.simpleicons.org/zod/7d8590" width="14" height="14" alt="Zod">&#8288;&nbsp;Zod · <img src="https://cdn.simpleicons.org/upstash/7d8590" width="14" height="14" alt="Upstash Redis">&#8288;&nbsp;Upstash Redis · REST APIs |
| **Cloud & infrastructure** | <img src="https://cdn.simpleicons.org/vercel/7d8590" width="14" height="14" alt="Vercel">&#8288;&nbsp;Vercel · <img src="https://cdn.simpleicons.org/cloudflareworkers/7d8590" width="14" height="14" alt="Cloudflare Workers">&#8288;&nbsp;Cloudflare Workers (Queues, Cron, Wrangler)<br><img src="https://cdn.simpleicons.org/docker/7d8590" width="14" height="14" alt="Docker">&#8288;&nbsp;Docker · <img src="https://cdn.simpleicons.org/kubernetes/7d8590" width="14" height="14" alt="Kubernetes GPU operators">&#8288;&nbsp;Kubernetes GPU operators |
| **Payments & email** | <img src="https://cdn.simpleicons.org/stripe/7d8590" width="14" height="14" alt="Stripe Billing">&#8288;&nbsp;Stripe Billing · <img src="https://cdn.simpleicons.org/stripe/7d8590" width="14" height="14" alt="Stripe Apps">&#8288;&nbsp;Stripe Apps · <img src="https://cdn.simpleicons.org/resend/7d8590" width="14" height="14" alt="Resend">&#8288;&nbsp;Resend · React Email<br>Web Push |
| **AI & agents** | Multi-agent systems · <img src="https://cdn.simpleicons.org/modelcontextprotocol/7d8590" width="14" height="14" alt="Model Context Protocol">&#8288;&nbsp;Model Context Protocol (MCP)<br><img src="https://cdn.simpleicons.org/nvidia/7d8590" width="14" height="14" alt="NVIDIA NeMo Agent Toolkit">&#8288;&nbsp;NVIDIA NeMo Agent Toolkit · <img src="https://cdn.simpleicons.org/claude/7d8590" width="14" height="14" alt="Claude Code Action">&#8288;&nbsp;Claude Code Action |
| **Testing & quality** | Playwright · axe accessibility · <img src="https://cdn.simpleicons.org/vitest/7d8590" width="14" height="14" alt="Vitest">&#8288;&nbsp;Vitest<br><img src="https://cdn.simpleicons.org/testinglibrary/7d8590" width="14" height="14" alt="Testing Library">&#8288;&nbsp;Testing Library · <img src="https://cdn.simpleicons.org/jest/7d8590" width="14" height="14" alt="Jest">&#8288;&nbsp;Jest · <img src="https://cdn.simpleicons.org/eslint/7d8590" width="14" height="14" alt="ESLint">&#8288;&nbsp;ESLint · <img src="https://cdn.simpleicons.org/prettier/7d8590" width="14" height="14" alt="Prettier">&#8288;&nbsp;Prettier |
| **DevOps & observability** | <img src="https://cdn.simpleicons.org/githubactions/7d8590" width="14" height="14" alt="GitHub Actions">&#8288;&nbsp;GitHub Actions · <img src="https://cdn.simpleicons.org/dependabot/7d8590" width="14" height="14" alt="Dependabot">&#8288;&nbsp;Dependabot · <img src="https://cdn.simpleicons.org/sentry/7d8590" width="14" height="14" alt="Sentry">&#8288;&nbsp;Sentry · <img src="https://cdn.simpleicons.org/posthog/7d8590" width="14" height="14" alt="PostHog">&#8288;&nbsp;PostHog<br><img src="https://cdn.simpleicons.org/pnpm/7d8590" width="14" height="14" alt="pnpm workspaces">&#8288;&nbsp;pnpm workspaces |
| **Security** | App security reviews · secret redaction · auth hardening<br><img src="https://cdn.simpleicons.org/cloudflare/7d8590" width="14" height="14" alt="Cloudflare Turnstile">&#8288;&nbsp;Cloudflare Turnstile |

## Open source

Full track record: [we-are-resilience.com/open-source](https://we-are-resilience.com/open-source)

### Merged

| Organization | Project | Pull requests |
| --- | --- | --- |
| NVIDIA | [cudaq-pulse](https://github.com/NVIDIA/cudaq-pulse) | [#120](https://github.com/NVIDIA/cudaq-pulse/pull/120) · [#152](https://github.com/NVIDIA/cudaq-pulse/pull/152) ([case study](writeups/cudaq-pulse-152.md)) · [#653](https://github.com/NVIDIA/cudaq-pulse/pull/653) |
| NVIDIA | [cudf](https://github.com/NVIDIA/cudf) | [#24990](https://github.com/NVIDIA/cudf/pull/24990) · [#24992](https://github.com/NVIDIA/cudf/pull/24992) |
| NVIDIA | [gpu-operator](https://github.com/NVIDIA/gpu-operator) | [#3076](https://github.com/NVIDIA/gpu-operator/pull/3076) |
| NVIDIA | [NeMo-Agent-Toolkit](https://github.com/NVIDIA/NeMo-Agent-Toolkit) | [#2392](https://github.com/NVIDIA/NeMo-Agent-Toolkit/pull/2392) · [#2426](https://github.com/NVIDIA/NeMo-Agent-Toolkit/pull/2426) · [#2428](https://github.com/NVIDIA/NeMo-Agent-Toolkit/pull/2428) ([case study](writeups/nemo-agent-toolkit-2428.md)) · [#2519](https://github.com/NVIDIA/NeMo-Agent-Toolkit/pull/2519) ([case study](writeups/nemo-agent-toolkit-2519.md)) |
| NVIDIA | [nodewright](https://github.com/NVIDIA/nodewright) | [#1070](https://github.com/NVIDIA/nodewright/pull/1070) · [#1112](https://github.com/NVIDIA/nodewright/pull/1112) · [#1127](https://github.com/NVIDIA/nodewright/pull/1127) |
| Anthropic | [buffa](https://github.com/anthropics/buffa) | [#713](https://github.com/anthropics/buffa/pull/713) ([case study](writeups/buffa-713.md)) |
| Anthropic | [claude-code-action](https://github.com/anthropics/claude-code-action) | [#1702](https://github.com/anthropics/claude-code-action/pull/1702) · [#1704](https://github.com/anthropics/claude-code-action/pull/1704) |

<details>
<summary>Show all merged contributions</summary>

| Organization | Project | Pull requests |
| --- | --- | --- |
| Cloudflare | [kumo](https://github.com/cloudflare/kumo) | [#1002](https://github.com/cloudflare/kumo/pull/1002) |
| agent-of-empires | [agent-of-empires](https://github.com/agent-of-empires/agent-of-empires) | [#4477](https://github.com/agent-of-empires/agent-of-empires/pull/4477) ([case study](writeups/agent-of-empires-4477.md)) · [#4772](https://github.com/agent-of-empires/agent-of-empires/pull/4772) |
| AWS Labs | [ferret-scan](https://github.com/awslabs/ferret-scan) | [#760](https://github.com/awslabs/ferret-scan/pull/760) ([case study](writeups/ferret-scan-760.md)) |
| ChainSafe | [lodestar](https://github.com/ChainSafe/lodestar) | [#10383](https://github.com/ChainSafe/lodestar/pull/10383) ([case study](writeups/lodestar-10383.md), [shipped in v2.0.0](https://github.com/ChainSafe/lodestar/releases/tag/v2.0.0)) |
| Meta | [astryx](https://github.com/meta/astryx) | [#7528](https://github.com/meta/astryx/pull/7528) ([case study](writeups/astryx-7528.md)) · [#9551](https://github.com/meta/astryx/pull/9551) |
| Meta | [lexical](https://github.com/meta/lexical) | [#9396](https://github.com/meta/lexical/pull/9396) |
| Microsoft | [TypeChat](https://github.com/microsoft/TypeChat) | [#458](https://github.com/microsoft/TypeChat/pull/458) |
| Paradigm | [reth](https://github.com/paradigmxyz/reth) | [#27899](https://github.com/paradigmxyz/reth/pull/27899) ([case study](writeups/reth-27899.md)) |

</details>

### In review

| Organization | Project | Pull requests |
| --- | --- | --- |
| NVIDIA | [cuda-quantum](https://github.com/NVIDIA/cuda-quantum) | [#6062](https://github.com/NVIDIA/cuda-quantum/pull/6062) |
| NVIDIA | [cudf](https://github.com/NVIDIA/cudf) | [#25635](https://github.com/NVIDIA/cudf/pull/25635) |
| Anthropic | [claude-code-action](https://github.com/anthropics/claude-code-action) | [#1902](https://github.com/anthropics/claude-code-action/pull/1902) |

<details>
<summary>Show all open pull requests</summary>

| Organization | Project | Pull requests |
| --- | --- | --- |
| Supabase | [postgres-meta](https://github.com/supabase/postgres-meta) | [#1186](https://github.com/supabase/postgres-meta/pull/1186) |
| AWS Labs | [stickler](https://github.com/awslabs/stickler) | [#740](https://github.com/awslabs/stickler/pull/740) |
| Meta | [stylex](https://github.com/meta/stylex) | [#1950](https://github.com/meta/stylex/pull/1950) |
| Microsoft | [mcp](https://github.com/microsoft/mcp) | [#3936](https://github.com/microsoft/mcp/pull/3936) |

</details>

Client work lives in private repositories. If my open-source work helps you, you can support it through [GitHub Sponsors](https://github.com/sponsors/WeAreResilience).

## Contact

If you have a remote contract or a project to collaborate on, I would be glad to hear about it: [info@we-are-resilience.com](mailto:info@we-are-resilience.com) · [we-are-resilience.com/contact](https://we-are-resilience.com/contact)
