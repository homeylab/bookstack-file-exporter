# Backup Behavior

[← Back to README](../README.md#documentation)

- [Format](#format)
  - [File Naming](#file-naming)
  - [Directory Layout](#directory-layout)
  - [Empty/New Pages](#emptynew-pages)
- [Images](#images)
  - [Secure image storage](#secure-image-storage)
- [Attachments](#attachments)
- [Modify Links](#modify-links)
  - [Markdown example](#markdown-example)
  - [HTML example](#html-example)
  - [Known limitations](#known-limitations)

## Format
Backups are exported in `.tgz` format and generated based off timestamp. Export names will be in the format: `%Y-%m-%d_%H-%M-%S` (Year-Month-Day_Hour-Minute-Second). The timestamp is **UTC** and notification bodies use the same UTC clock. *Files are first pulled locally to create the tarball and then can be sent to object storage if needed*. Example file name: `bookstack_export_2023-09-22_07-19-54.tgz`.

The exporter can also do housekeeping duties and keep a configured number of archives and delete older ones. See `keep_last` property in the [Configuration](configuration.md#options-and-descriptions) section. Object storage provider configurations include their own `keep_last` property for flexibility.

**A few behaviors worth knowing about partial runs and pruning**:
- A run that drops content (a failed node export or asset download) publishes its archive as `bookstack_export_<timestamp>_partial.tgz`. The `_partial` marker reflects **content** loss only; a failure that occurs after archive is completely written/named does not add the marker.
- Retention is scoped to the run's `export_level`; a run of one level never prunes another level's archives, whether local or on a remote `object_storage` target.
- Within a level, complete archives and `*_partial.tgz` archives are independent retention groups: `keep_last` keeps the newest `N` of each group separately. A partial run only adds to the partial group, so it can never push the complete-archive count over `keep_last` — a partial run structurally cannot evict a complete backup. (If the complete count already exceeds `keep_last`, for example because `keep_last` was lowered, the surplus is pruned down to `N` on a later run, the same as any other retention pass.)
- With `keep_last: -1`, a partial run deletes local copies for that level, the same as a clean run, but only after at least one remote upload for the run succeeds (if every upload fails, the run fails before local cleanup, so the local copies are kept).
- In-progress (mid-write) archives are written as `*.tgz.incomplete` and are swept automatically at the start of the next run if orphaned.

### File Naming
For file names, `slug` names (from Bookstack API) are used, as such certain characters like `!`, `/` will be ignored and spaces replaced in page names/titles. If a page has an empty `slug` but is not an ignored draft (see [Empty/New Pages](#emptynew-pages)), the exporter falls back to the page name run through Django's `slugify` function to generate a valid slug. Example: `My Page.bin Name!` will be converted to `my-page-bin-name`.

You may also notice some directories (books) and/or files (pages) in the archive have a random string at the end, example - `nKA`: `user-and-group-management-nKA`. This is expected and is because there were resources with the same name created in another shelve and bookstack adds a string at the end to ensure uniqueness.

Images and attachments are named differently: each file starts with its BookStack ID, as `{id}-{name}`. Names can repeat on a page, and the ID keeps every file and stays the same between exports.

| Name in BookStack | File in the archive |
| ----------------- | ------------------- |
| `report.pdf` | `60-report.pdf` |
| `a/b: notes.txt` | `61-a-b- notes.txt` |
| `Quarterly report` (uploaded as a PDF) | `62-Quarterly report.pdf` |

- Slashes, control characters and the other characters that Windows doesn't allow (`:`, `*`, `?`, `"`, `<`, `>`, `|`, `\`) are replaced with `-`.
- An attachment renamed without its original extension gets it back.
- File names over 255 bytes are shortened before the extension, because most file systems can't extract them.

### Directory Layout
All sub directories will be created as required during the export process.
```
Shelves --> Books --> Chapters --> Pages

## Example
kafka (shelf)
---> controller (book)
    ---> settings (chapter)
        ---> retention-settings.md (page)
        ---> retention-settings_meta.json
            ...
        ---> compression.html (page)
        ---> compression.pdf
        ---> compression_meta.json
            ...
        ---> optional-config.md (page)
            ...
        ---> main.md (page)
            ...
---> broker (book)
    ---> settings.md (page)
        ...
    ---> deploy.md (page)
        ...
kafka-apps (shelf)
---> schema-registry (book)
    ---> protobuf.md (page)
        ...
    ---> settings.md (page)
        ...

## Example with image and attachment layout
# unassigned dir is used for books with no shelf
unassigned (shelf)
---> test (book)
    ---> images (image_dir)
        ---> test_page (page directory)
            ---> 1-img-001.png
            ---> 2-img-002.png
        ---> rec-page
            ---> 3-img-010.png
            ---> 4-img-020.png
    --> attachments (attachment_dir)
        ---> test_page (page directory)
            ---> 1-something.config
            ---> 2-something_else.config
        ---> rec-page
            ---> 3-test_output.log
            ---> 4-actual_output.log
    ---> test_page.md (page)
            ...
    ---> rec_page (page)
        ---> rec_page.md
        ---> rec_page.pdf

```

Another example is shown below:

```
## From first example above:
# programming = shelf
# book = react
# basics = page

bookstack_export_2023-11-28_06-24-25/programming/react/basics.md
bookstack_export_2023-11-28_06-24-25/programming/react/basics.pdf
bookstack_export_2023-11-28_06-24-25/programming/react/images/basics/21-YKvimage.png
bookstack_export_2023-11-28_06-24-25/programming/react/images/basics/22-dwwimage.png
bookstack_export_2023-11-28_06-24-25/programming/react/images/basics/23-NzZimage.png
bookstack_export_2023-11-28_06-24-25/programming/react/images/nextjs/24-next1.png
bookstack_export_2023-11-28_06-24-25/programming/react/images/nextjs/25-tips.png
bookstack_export_2023-11-28_06-24-25/programming/react/attachments/nextjs/11-sample.config
bookstack_export_2023-11-28_06-24-25/programming/react/attachments/nextjs/12-sample_output.log
bookstack_export_2023-11-28_06-24-25/programming/react/nextjs.md
bookstack_export_2023-11-28_06-24-25/programming/react/nextjs.pdf
```

Books without a shelf will be put in a shelve folder named `unassigned`.

A book on several shelves is saved in full under each of them, including its images and attachments, so every shelf's folder is complete. It is only downloaded once, but the archive grows by the book's size for each extra shelf. For example, if `react` is also on a `frontend` shelf:

```
bookstack_export_2023-11-28_06-24-25/programming/react/basics.md
bookstack_export_2023-11-28_06-24-25/frontend/react/basics.md
```

### Empty/New Pages
Unsaved **draft** pages are ignored: a page created but never saved has no content and no slug, so the exporter skips it. BookStack returns these as `"name": "New Page"` with an empty `"slug": ""`, and the exporter recognizes them by that default *New Page* name — so a non-English instance whose default title differs is not matched.

A **saved** page with a real slug but an empty body is *not* a draft and is *not* ignored: it is exported normally (title only). Empty containers behave symmetrically — a book or chapter with no pages produces no files, since only pages (leaves) yield output.

## Images
Images will be dumped in a separate directory, `images` within the page parent (book/chapter) directory it belongs to. The relative path will be `{parent}/images/{page}/{id}-{image_name}`, see [File Naming](#file-naming). As shown earlier:

```
bookstack_export_2023-11-28_06-24-25/programming/react/images/basics/22-dwwimage.png
bookstack_export_2023-11-28_06-24-25/programming/react/images/basics/23-NzZimage.png
bookstack_export_2023-11-28_06-24-25/programming/react/images/nextjs/24-next1.png
bookstack_export_2023-11-28_06-24-25/programming/react/images/nextjs/25-tips.png
```

**Note you may see old images in your exports. This is because, by default, Bookstack retains images/drawings that are uploaded even if no longer referenced on an active page. Admins can run `Cleanup Images` in the Maintenance Settings or via [CLI](https://www.bookstackapp.com/docs/admin/commands/#cleanup-unused-images) to remove them.**

If an API call to get an image or its metadata fails, the exporter will skip the image and log the error. If using `modify_links` option, the image links in the document will be untouched and in its original form. All API calls are retried 3 times after initial failure.

### Secure image storage
By default the exporter fetches each image from its **public image URL** (`/uploads/images/...`) — the URL BookStack embeds in page content, served directly and unauthenticated for `local` and `s3` storage.

If BookStack uses **secure image storage** (`STORAGE_IMAGE_TYPE=local_secure` or `local_secure_restricted`), that public URL is not token-authenticated: it redirects to the login page instead of returning the image. The exporter detects the login/HTML response and automatically retries through the **authenticated image API** (`GET /api/image-gallery/{id}/data`), which is permission-checked inside BookStack and requires **BookStack v25.11+**.

No configuration is required — an instance with a mix of public and secure images works with no toggling, at the cost of one extra request per secure image (public images are unaffected). On BookStack older than v25.11 a secure image cannot be retrieved by any route and is skipped, marking the run partial; public image storage works on all versions.

## Attachments
Attachments will be dumped in a separate directory, `attachments` within the page parent (book/chapter) directory it belongs to. The relative path will be `{parent}/attachments/{page}/{id}-{attachment_name}`, see [File Naming](#file-naming). As shown earlier:

```
bookstack_export_2023-11-28_06-24-25/programming/react/attachments/nextjs/11-sample.config
bookstack_export_2023-11-28_06-24-25/programming/react/attachments/nextjs/13-sample_package.json
...
...
```

**Note attachments that are just external links are ignored. Only attachments that are shown as `external: False` will be exported.**

[Reference](https://demo.bookstackapp.com/api/docs#attachments-list) and excerpt from Bookstack API docs:
> Get a listing of attachments visible to the user. The external property indicates whether the attachment is simple a link. A false value for the external property would indicate a file upload.

If an API call to get an attachment or its metadata fails, the exporter will skip the attachment and log the error. If using `modify_links` option, the attachment links in the document will be untouched and in its original form. All API calls are retried 3 times after initial failure.

## Modify Links
**To use this feature, `assets.export_images` should be set to `true` and/or `assets.export_attachments` should be set to `true`.**

The configuration item, `assets.modify_links`, can be set to `true` to rewrite image and attachment URL links in exported files to local relative paths. This feature makes your `markdown` and `html` exports fully portable — assets resolve locally without a network connection to the Bookstack instance.

- **Eligible formats**: `markdown` and `html` only. PDF, plaintext, and zip are not eligible for link rewriting.
- **Scope**: rewrites image `src` attributes and their outer anchor `href` wrappers; rewrites links to attachments and embedded attachments, such as videos, audio and PDFs. Does **not** rewrite inter-page, inter-book, inter-chapter, or inter-shelf links (deferred to a future issue).
- **Special characters**: links are percent-encoded so that they work, such as `42-my%20file.pdf` for a file named `42-my file.pdf`.
- **Page text**: if a page also shows a rewritten URL as text, such as in a code block, that text changes too. In `markdown`, this happens even if the page doesn't link to the URL.
- **Removed key**: the legacy `modify_markdown` key was removed in v3.0.0. Rename it to `modify_links` in your configuration.

### Markdown example

```
## before
[![pool-topology-1.png](https://demo.bookstack/uploads/images/gallery/2023-07/scaled-1680-/pool-topology-1.png)](https://demo.bookstack/uploads/images/gallery/2023-07/pool-topology-1.png)

## after
[![pool-topology-1.png](images/{page_name}/31-pool-topology-1.png)](images/{page_name}/31-pool-topology-1.png)
```

### HTML example

Bookstack HTML exports wrap images in an anchor tag (click-to-zoom). Both the
`<img src>` and the outer `<a href>` are rewritten to the same local file.
Images appear in one of two forms; both are localized:

```html
<!-- before: remote "scaled" thumbnail src (older bookstack installations) -->
<a href="https://demo.bookstack/uploads/images/gallery/2023-07/pool-topology-1.png">
  <img src="https://demo.bookstack/uploads/images/gallery/2023-07/scaled-1680-/pool-topology-1.png">
</a>

<!-- before: inline base64 src (recent bookstack installations) -->
<a href="https://demo.bookstack/uploads/images/gallery/2023-07/pool-topology-1.png">
  <img src="data:image/png;base64,...">
</a>

<!-- after (both forms): src and href point at the one local file -->
<a href="images/{page_name}/31-pool-topology-1.png">
  <img src="images/{page_name}/31-pool-topology-1.png">
</a>
```

Inline base64 images are de-inlined to the local file (shrinking the export by
up to ~700 KB per full-size image). A base64 image **not** wrapped in a
downloadable anchor is left inline (it still resolves offline).

Attachment links are rewritten from the live URL to a local relative path.

```html
<!-- before: attachment link -->
<a href="https://demo.bookstack/attachments/42">my-config.yml</a>

<!-- after -->
<a href="attachments/{page_name}/42-my-config.yml">my-config.yml</a>
```

### Known limitations

Markdown link rewriting is a plain text substitution: if an asset URL appears verbatim anywhere in the markdown (code block, comment, plain text), it is also rewritten. HTML rewriting is scoped to `<img src>` / `<a href>` attributes only, so it is unaffected.

