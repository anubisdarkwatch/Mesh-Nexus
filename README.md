# Mesh Nexus landing page

This branch provides the optional landing address for the unified [Mesh Nexus website](https://anubisdarkwatch.github.io/Nexus-GO/nexus.html). Source, firmware and documentation remain in the original repositories. The redirect keeps Web Serial on the same host.

Use Settings → Pages for Mesh-Nexus with **Deploy from a branch**, **gh-pages**, **/ (root)**. Confirm the project URL first. For the optional custom domain, follow the [verification and DNS plan](https://github.com/anubisdarkwatch/Nexus-GO/blob/gh-pages/DEPLOYMENT.md). This branch deliberately ships without a CNAME until ownership is verified.

The root opens the homepage. #docs opens the manual, #devices opens the directory and board fragments such as #L2 open the corresponding flasher. Unrecognized fragments return to the homepage. No query string is forwarded.
