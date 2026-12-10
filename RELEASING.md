# Releasing a new version of Kutu

GitHub builds every release, so what people download always matches the code here and has passed every test.

1. Change the version in `kutu_app/__init__.py`, for example `__version__ = "1.1.0"`, and the version on the download button in `docs/index.html` and `docs/tr/index.html` (the tests fail until all three match). Commit and push.
2. Wait for the **Build** check on that commit to turn green (the Actions tab, about 15 minutes).
3. Make a tag with the same version and a `v` in front, and push it. In GitHub Desktop: History, right-click the commit, **Create Tag…**, type `v1.1.0`, then **Push origin**.
4. GitHub tests and builds again, then makes a **draft** release with `Kutu-Setup.exe` and `SHA256SUMS`.
5. Open Releases, edit the draft, write what's new in plain words, and click **Publish release**.

Kutu looks for a new release when it starts and every six hours, so people see the update notice soon after you publish. The download button in the README always points at the newest published release, so it never needs changing. Nothing goes out before step 5.

**If the tag and the version don't match,** the build stops and says so. Delete the tag (GitHub Desktop: right-click it, **Delete Tag**), fix whichever one was wrong, and try again.

**To build on your own PC** (for testing, not for releases): `build_exe.bat`.
