# HTB Web Penetration Tester / CWES Path

The official [Web Penetration Tester job-role path](https://academy.hackthebox.com/preview/certifications/htb-certified-web-exploitation-specialist)
leads to the HTB Certified Web Exploitation Specialist (CWES) exam. The module list changes over time; this is the
current topic map, with 1–3 short points to retain for each area.

| Topic | What to keep in mind |
|---|---|
| Web Requests | Understand methods, headers, cookies, status codes, and request/response structure; repeat and compare requests with Burp or ZAP. |
| Introduction to Web Applications | Map the client/server flow, common architectures, and trust boundaries; never test beyond the stated scope. |
| Using Web Proxies | Use Burp/ZAP Proxy to capture traffic, Repeater to replay requests, and history to build a complete application map. |
| Information Gathering - Web Edition | Combine DNS, certificates, crawling, archives, robots/sitemaps, headers, and technology fingerprinting; verify findings instead of trusting a scanner. |
| Web Fuzzing | Fuzz endpoints, parameters, virtual hosts, and values with context-aware wordlists; use status, length, headers, timing, and content differences to judge hits. |
| JavaScript Deobfuscation | Beautify/minify, trace sources and strings, and understand code flow; hidden comments or source maps can expose endpoints, credentials, or logic, but do not assume every secret is in scope. |
| Cross-Site Scripting (XSS) | Identify reflected, stored, and DOM sinks; test with harmless proof-of-concept payloads and explain browser execution, origin, and user impact. |
| SQL Injection Fundamentals | Trace untrusted input into database queries; validate with engine-specific syntax, Boolean/error/time behavior, and data-flow impact before attempting OS-level access. |
| SQLMap Essentials | Know request capture, parameter selection, database enumeration, and safe output handling; use automation only where authorized and verify findings manually. |
| Command Injections | Test OS command separators, quoting, encodings, blind behavior, and filter bypasses; distinguish command injection from arbitrary code execution and avoid unnecessary destructive commands. |
| File Upload Attacks | Check extension/MIME/content validation and server execution rules; test harmless paths, rename extensions, and path handling, then document the resulting server-side impact. |
| Server-side Attacks | Trace server-side requests and template/include processing; look for SSRF, SSTI, SSI, internal reachability, and whether a vulnerability can be chained safely. |
| Login Brute Forcing | Match credentials to a specific username/protocol/endpoint; respect scope and rate limits, detect lockouts/CAPTCHAs, and prefer high-value user lists over blind spraying. |
| Broken Authentication | Check password/reset flows, MFA, session creation, logout, account enumeration, and credential recovery; verify the actual authorization boundary, not only login success. |
| Web Attacks | Test HTTP method handling, object-level authorization (IDOR), and XML parsers securely; preserve evidence for verb changes, alternate object IDs, and XXE effects. |
| File Inclusion | Separate local and remote file inclusion, wrappers, path traversal, encoding, and log/session poisoning; prioritize evidence of data access or code execution over payload volume. |
| Attacking GraphQL | Enumerate schema/introspection and operations, but test authorization at each resolver; GraphQL errors, aliases, batching, and nested objects often reveal hidden or excessive data access. |
| API Attacks | Apply the OWASP API Security Top 10 to REST/GraphQL-style services; test object, function, rate-limit, mass-assignment, and data-filtering failures from both user roles. |
| Attacking Common Applications | Fingerprint CMS/custom/internal applications, enumerate versions and misconfigurations, and use application-specific attack paths only after validating them in scope. |
| Bug Bounty Hunting Process | Follow the program scope and rules, reproduce safely, minimize harm, and report a clear root cause, impact, steps, evidence, and remediation. |

For a study loop: **scope → request/technology map → input and trust-boundary inventory → focused hypothesis → minimal proof → impact analysis → report**.

The [HTB CWES exam page](https://academy.hackthebox.com/preview/certifications/htb-certified-web-exploitation-specialist)
also requires commercial-grade reporting and may evaluate candidates on chained web, API, and bug-bounty-style findings.