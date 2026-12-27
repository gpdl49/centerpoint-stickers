package xyz.vidur.stickers

import android.app.Activity
import android.app.AlertDialog
import android.content.ActivityNotFoundException
import android.content.Intent
import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.Animatable
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.text.InputFilter
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.WindowInsets
import android.view.WindowManager
import android.view.inputmethod.InputMethodManager
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.ScrollView
import android.widget.TextView
import android.window.OnBackInvokedCallback
import org.json.JSONException
import net.openid.appauth.AuthorizationException
import net.openid.appauth.AuthorizationResponse
import java.io.IOException
import java.net.UnknownHostException
import java.util.Locale
import java.util.concurrent.Executors

@Suppress("DEPRECATION", "OVERRIDE_DEPRECATION")
class MainActivity : Activity() {
    private enum class Tab(val label: String) { BROWSE("Browse"), PERSONAL("My packs"), SUBMIT("Submit") }

    private val api = CatalogApi()
    private var signIn: SubmitterSignIn? = null
    private lateinit var store: PackStore
    private val worker = Executors.newSingleThreadExecutor()
    private val previews = Executors.newFixedThreadPool(3)
    private lateinit var root: FrameLayout
    private lateinit var body: LinearLayout
    private lateinit var scaffold: LinearLayout
    private lateinit var status: TextView
    private var backAction: (() -> Unit)? = null
    private var backCallback: OnBackInvokedCallback? = null
    private var progress: View? = null
    @Volatile private var screen = 0
    private var tab = Tab.BROWSE
    private var catalog = emptyList<CatalogPack>()
    private var catalogStatus = ""
    private var submissionUri: Uri? = null
    private var submissionLabel: TextView? = null
    private var account: LinearLayout? = null
    private var personalUris = emptyList<Uri>()
    private var trayUri: Uri? = null
    private var photosLabel: TextView? = null
    private var trayLabel: TextView? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE)
        store = PackStore(this)
        signIn = oidcConfig?.let { SubmitterSignIn(this, it) }
        catalog = store.cachedCatalog()
        tab = Tab.entries.getOrElse(savedInstanceState?.getInt("tab") ?: 0) { Tab.BROWSE }
        showTab(tab)
        if (tab == Tab.BROWSE) refreshCatalog()
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        outState.putInt("tab", tab.ordinal)
    }

    override fun onDestroy() {
        screen++
        clearBackCallback()
        previews.shutdownNow()
        worker.shutdown()
        signIn?.close()
        super.onDestroy()
    }

    override fun onBackPressed() {
        if (progress != null) return
        val action = backAction
        if (action != null) action() else super.onBackPressed()
    }

    private fun clearBackCallback() {
        if (Build.VERSION.SDK_INT >= 33) {
            backCallback?.let { onBackInvokedDispatcher.unregisterOnBackInvokedCallback(it) }
            backCallback = null
        }
    }

    private fun updateBackCallback() {
        if (Build.VERSION.SDK_INT >= 33) {
            clearBackCallback()
            if (backAction != null || progress != null) {
                backCallback = OnBackInvokedCallback { onBackPressed() }
                onBackInvokedDispatcher.registerOnBackInvokedCallback(0, requireNotNull(backCallback))
            }
        }
    }

    private fun showTab(destination: Tab) {
        tab = destination
        when (destination) {
            Tab.BROWSE -> browse()
            Tab.PERSONAL -> personal()
            Tab.SUBMIT -> submitForm()
        }
    }

    private fun page(title: String, subtitle: String, back: (() -> Unit)? = null) {
        screen++
        backAction = back
        updateBackCallback()
        submissionLabel = null
        account = null
        photosLabel = null
        trayLabel = null
        root = FrameLayout(this).apply { setBackgroundColor(PAPER) }
        scaffold = column().apply { setPadding(dp(20), dp(10), dp(20), dp(10)) }
        root.addView(scaffold, FrameLayout.LayoutParams(-1, -1))
        root.setOnApplyWindowInsetsListener { _, insets ->
            if (Build.VERSION.SDK_INT >= 30) {
                val edges = insets.getInsets(
                    WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout() or WindowInsets.Type.ime(),
                )
                root.setPadding(edges.left, edges.top, edges.right, edges.bottom)
            } else {
                root.setPadding(
                    insets.systemWindowInsetLeft, insets.systemWindowInsetTop,
                    insets.systemWindowInsetRight, insets.systemWindowInsetBottom,
                )
            }
            insets
        }
        setContentView(root)
        root.requestApplyInsets()

        if (back != null) {
            scaffold.addView(button("‹  Back", action = back))
        } else {
            val navigation = row()
            Tab.entries.forEach { item ->
                navigation.addView(button(item.label, active = item == tab) {
                    if (tab != item) showTab(item)
                }, LinearLayout.LayoutParams(0, -2, 1f).apply { marginEnd = dp(4) })
            }
            scaffold.addView(navigation)
        }
        val scroll = ScrollView(this).apply { clipToPadding = false }
        scaffold.addView(scroll, LinearLayout.LayoutParams(-1, 0, 1f))
        body = column().apply { setPadding(0, dp(12), 0, dp(18)) }
        scroll.addView(body)
        body.addView(label(title, 34, INK, bold = true))
        body.addView(label(subtitle, 16, MUTED).apply { setPadding(0, dp(4), 0, dp(12)) })
        status = label("", 15, INK).apply {
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
            visibility = View.GONE
        }
        scaffold.addView(status)
    }

    private fun browse() {
        page("Sticker catalog", "Discover original packs for WhatsApp.")
        val actions = row()
        actions.addView(button("Refresh") { refreshCatalog() })
        actions.addView(button("Blocked publishers") { blockedPublishers() })
        body.addView(actions)
        val visible = catalog.filter { it.publisher !in store.blockedPublishers() }
        if (visible.isEmpty()) {
            body.addView(label(
                if (catalog.isEmpty()) "No packs to display. Refresh to check for published packs."
                else "All available packs are from publishers you’ve blocked.", 16, MUTED,
            ))
        }
        visible.forEach { pack ->
            packCard(pack.name, "${pack.publisher}  ·  ${pack.stickers.size} stickers" +
                if (pack.animated) "  ·  Animated" else "") { catalogDetail(pack) }
        }
        message(catalogStatus)
    }

    private fun refreshCatalog() {
        work("Refreshing catalog", task = {
            val json = api.catalog()
            val packs = parseCatalog(json)
            store.cacheCatalog(json)
            packs
        }, failure = { explanation ->
            catalogStatus = if (catalog.isEmpty()) explanation else "Showing saved catalog. $explanation"
            message(catalogStatus)
        }) { packs ->
            catalog = packs
            catalogStatus = ""
            browse()
        }
    }

    private fun blockedPublishers() {
        page("Blocked publishers", "Manage who appears in your catalog.", back = ::browse)
        val blocked = store.blockedPublishers().sortedBy { it.lowercase(Locale.ROOT) }
        if (blocked.isEmpty()) body.addView(label("You haven’t blocked any publishers.", 16, MUTED))
        blocked.forEach { publisher ->
            packCard(publisher, "Unblock publisher") {
                store.setBlocked(publisher, false)
                blockedPublishers()
            }
        }
    }

    private fun catalogDetail(pack: CatalogPack) {
        page(pack.name, "${pack.publisher}  ·  ${pack.stickers.size} stickers" +
            if (pack.animated) "  ·  Animated" else "", back = ::browse)
        val saved = store.find(PackStore.catalogId(pack.id))
        body.addView(button("Add to WhatsApp", active = true) {
            chooseClient { client ->
                if (saved != null && saved.version == pack.version) launchWhatsApp(saved, client)
                else installCatalogPack(pack, client)
            }
        })
        body.addView(button("Report pack") { report(pack) })
        body.addView(button("Block publisher") {
            AlertDialog.Builder(this).setTitle("Block ${pack.publisher}?")
                .setMessage("Packs from this publisher will be hidden from your catalog on this device.")
                .setNegativeButton("Cancel", null)
                .setPositiveButton("Block") { _, _ ->
                    store.setBlocked(pack.publisher, true)
                    browse()
                }.show()
        })
        if (saved != null && saved.version == pack.version) {
            stickerGrid(saved.stickers.map { it.emojis }) { index ->
                savedImage(saved, saved.stickers[index].filename)
            }
        } else {
            stickerGrid(pack.stickers.take(30).map { it.emojis }) { index ->
                api.asset(pack.stickers[index].url, if (pack.animated) StickerRules.ANIMATED_LIMIT else StickerRules.STATIC_LIMIT)
            }
        }
    }

    private fun installCatalogPack(pack: CatalogPack, client: String) {
        work("Preparing stickers", task = {
            StickerRules.pack(pack.name, pack.publisher, pack.version, pack.stickers.map { it.emojis })
            require(pack.id.isNotBlank() && pack.stickers.map { it.id }.distinct().size == pack.stickers.size) {
                "The catalog pack has invalid sticker identifiers."
            }
            val tray = api.asset(pack.trayUrl, StickerRules.TRAY_LIMIT)
            val limit = if (pack.animated) StickerRules.ANIMATED_LIMIT else StickerRules.STATIC_LIMIT
            val images = pack.stickers.map { api.asset(it.url, limit) to it.emojis }
            store.install(PackStore.catalogId(pack.id), pack.name, pack.publisher, pack.version, pack.animated, tray, images)
        }) { saved -> launchWhatsApp(saved, client) }
    }

    private fun report(pack: CatalogPack) {
        val reason = entry("Reason", 500, multiline = true)
        val wrapper = column().apply {
            setPadding(dp(20), 0, dp(20), 0)
            addView(reason)
        }
        val dialog = AlertDialog.Builder(this).setTitle("Report ${pack.name}")
            .setMessage("Your reason will be sent to the catalog operator.")
            .setView(wrapper).setNegativeButton("Cancel", null).setPositiveButton("Send report", null).create()
        dialog.setOnShowListener {
            dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
                val text = reason.text.toString().trim()
                if (text.isBlank()) {
                    reason.error = "Enter a reason."
                } else {
                    dialog.dismiss()
                    work("Sending report", task = { api.report(pack.id, text) }) { message("Report sent.") }
                }
            }
        }
        dialog.show()
    }

    private fun personal() {
        page("My packs", "Create private sticker packs from your own artwork.")
        body.addView(button("Create a pack", active = true) {
            personalUris = emptyList()
            trayUri = null
            createPack()
        })
        val packs = store.all().filter { it.personal }
        if (packs.isEmpty()) body.addView(label("Your saved packs will appear here.", 16, MUTED))
        packs.forEach { pack ->
            packCard(pack.name, "${pack.publisher}  ·  ${pack.stickers.size} stickers") { personalDetail(pack) }
        }
    }

    private fun createPack() {
        page("Create a pack", "Choose 3 to 30 still images you created. They are saved on this device.", back = ::personal)
        val name = formField("Pack name", 128)
        val publisher = formField("Publisher name", 128)
        body.addView(button("Choose sticker images") { pick(PERSONAL_IMAGES, multiple = true) })
        photosLabel = label("No images selected", 14, MUTED).also { body.addView(it) }
        body.addView(button("Choose a tray image") { pick(TRAY_IMAGE) })
        trayLabel = label("The first sticker is used by default.", 14, MUTED).also { body.addView(it) }
        val tags = formField("Emoji tags for all stickers (optional)", 100,
            "Up to three, separated by commas.")
        body.addView(button("Save pack", active = true) {
            val title = name.text.toString().trim()
            val creator = publisher.text.toString().trim()
            val emojis = tags.text.toString().split(',').map(String::trim).filter(String::isNotEmpty)
            val selected = personalUris
            val tray = trayUri ?: selected.firstOrNull()
            work("Saving your pack", task = {
                StickerRules.pack(title, creator, "1", List(selected.size) { emojis })
                val trayBitmap = StickerImages.normalized(StickerImages.read(contentResolver, requireNotNull(tray)), 96)
                val trayBytes = try {
                    StickerImages.encodeTray(trayBitmap)
                } finally {
                    trayBitmap.recycle()
                }
                val stickers = selected.mapIndexed { index, uri ->
                    try {
                        val bitmap = StickerImages.normalized(StickerImages.read(contentResolver, uri), 512)
                        try {
                            StickerImages.encodeSticker(bitmap) to emojis
                        } finally {
                            bitmap.recycle()
                        }
                    } catch (error: Exception) {
                        throw IllegalArgumentException("Image ${index + 1}. ${describe(error)}", error)
                    }
                }
                store.install(PackStore.personalId(), title, creator, "1", false, trayBytes, stickers)
            }) { saved -> personalDetail(saved) }
        })
    }

    private fun personalDetail(pack: SavedPack) {
        page(pack.name, "${pack.publisher}  ·  ${pack.stickers.size} stickers", back = ::personal)
        body.addView(button("Add to WhatsApp", active = true) {
            chooseClient { client -> launchWhatsApp(pack, client) }
        })
        stickerGrid(pack.stickers.map { it.emojis }) { index -> savedImage(pack, pack.stickers[index].filename) }
    }

    private fun submitForm() {
        page("Submit artwork", "Send an original sticker for operator review.")
        submissionUri = null
        val client = signIn
        if (client == null) {
            body.addView(label(
                "Submissions aren’t available in this version of the app. You can still browse packs and create your own.",
                16, MUTED,
            ))
            return
        }
        account = column().also { body.addView(it) }
        showAccount()
        body.addView(button("Choose an image") { pick(SUBMISSION_IMAGE) })
        submissionLabel = label("Still PNG, JPEG or WebP up to 8 MiB.", 14, MUTED).also { body.addView(it) }
        body.addView(button("Read submission terms") {
            AlertDialog.Builder(this).setTitle("Submission terms")
                .setMessage(
                    "Submit only original artwork you created and have the rights to share. " +
                        "By submitting, you give the operator permission to review it and, if approved, " +
                        "include it in the public sticker catalog for download and use in WhatsApp. " +
                        "Artwork containing harassment, hate, explicit sexual content, or personal information is prohibited.",
                )
                .setPositiveButton("Done", null).show()
        })
        val terms = checkbox("I accept the submission terms.")
        val rights = checkbox("I created this artwork and hold the rights to share it.")
        body.addView(button("Send submission", active = true) submission@{
            val selected = submissionUri
            if (selected == null || !terms.isChecked || !rights.isChecked) {
                message("Choose an image and check both boxes.")
                return@submission
            }
            val session = SubmitterSessions.current()
            if (session == null) {
                showAccount()
                message("Sign in to send your submission.")
                return@submission
            }
            val accepted = terms.isChecked
            val confirmed = rights.isChecked
            work("Sending submission", task = {
                val bytes = StickerImages.read(contentResolver, selected)
                try {
                    api.submit(bytes, StickerImages.submissionType(bytes), session.accessToken, accepted, confirmed)
                } catch (error: SessionRejectedException) {
                    SubmitterSessions.clear(session)
                    throw error
                }
            }, failure = {
                showAccount()
                message(it)
            }) {
                submitForm()
                message("Submission sent for review.")
            }
        })
    }

    private fun showAccount() {
        val section = account ?: return
        val client = signIn ?: return
        section.removeAllViews()
        val session = SubmitterSessions.current()
        if (session == null) {
            section.addView(label("Sign in to submit artwork. You don’t need an account for anything else.", 16, MUTED))
            section.addView(button("Sign in", active = true) {
                work("Opening sign-in", task = client::signInIntent) { openBrowser(it, SIGN_IN_REQUEST) }
            })
        } else {
            section.addView(label("You’re signed in to submit artwork.", 16, MUTED))
            section.addView(button("Sign out") { signOut(client, session) })
        }
    }

    private fun signOut(client: SubmitterSignIn, session: SubmitterSession) {
        // Forget the tokens first so that sign-out holds on this device even when offline.
        SubmitterSessions.clear(session)
        showAccount()
        work("Signing out", task = {
            client.revoke(session)
            runCatching { client.signOutIntent(session) }.getOrNull()
        }) { intent ->
            message("Signed out of this app.")
            if (intent != null) openBrowser(intent, SIGN_OUT_REQUEST)
        }
    }

    private fun openBrowser(intent: Intent, code: Int) {
        try {
            startActivityForResult(intent, code)
        } catch (_: ActivityNotFoundException) {
            message("Install a web browser to continue.")
        }
    }

    private fun finishSignIn(data: Intent?) {
        val client = signIn ?: return
        val response = data?.let(AuthorizationResponse::fromIntent)
        if (response == null) {
            message(SubmitterSignIn.explain(data?.let(AuthorizationException::fromIntent)))
            return
        }
        work("Signing in", task = { SubmitterSessions.save(client.exchange(response)) }) {
            showAccount()
            message("Signed in.")
        }
    }

    private fun pick(code: Int, multiple: Boolean = false) {
        val intent = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
            type = "image/*"
            addCategory(Intent.CATEGORY_OPENABLE)
            putExtra(Intent.EXTRA_ALLOW_MULTIPLE, multiple)
        }
        try {
            startActivityForResult(intent, code)
        } catch (_: ActivityNotFoundException) {
            message("This device has no image picker.")
        }
    }

    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode == WHATSAPP_REQUEST) {
            val error = data?.getStringExtra("validation_error")
            if (resultCode == RESULT_OK) message("WhatsApp added the pack.")
            else if (error != null) message("WhatsApp rejected this pack. $error")
            return
        }
        if (requestCode == SIGN_IN_REQUEST) {
            finishSignIn(data)
            return
        }
        if (requestCode == SIGN_OUT_REQUEST) {
            message("Signed out of this app.")
            return
        }
        if (resultCode != RESULT_OK || data == null) return
        when (requestCode) {
            SUBMISSION_IMAGE -> {
                submissionUri = data.data
                submissionLabel?.text = if (submissionUri != null) "Image selected" else "Choose an image."
            }
            TRAY_IMAGE -> {
                trayUri = data.data
                trayLabel?.text = if (trayUri != null) "Tray image selected" else "The first sticker is used by default."
            }
            PERSONAL_IMAGES -> {
                val clip = data.clipData
                val selected = if (clip == null) listOfNotNull(data.data)
                else (0 until minOf(clip.itemCount, 31)).mapNotNull { clip.getItemAt(it).uri }.distinct()
                if ((clip?.itemCount ?: selected.size) > 30) {
                    message("Select up to 30 images.")
                    return
                }
                personalUris = selected
                photosLabel?.text = resources.getQuantityString(R.plurals.images_selected, selected.size, selected.size)
            }
        }
    }

    private fun chooseClient(action: (String) -> Unit) {
        val available = WhatsApp.clients.filter { (pkg, _) ->
            Intent(WhatsApp.ACTION).setPackage(pkg).resolveActivity(packageManager) != null
        }
        when (available.size) {
            0 -> message("Install a current version of WhatsApp or WhatsApp Business to add packs.")
            1 -> action(available.single().first)
            else -> AlertDialog.Builder(this).setTitle("Add sticker pack to")
                .setItems(available.map { it.second }.toTypedArray()) { _, index -> action(available[index].first) }
                .show()
        }
    }

    private fun launchWhatsApp(pack: SavedPack, client: String) {
        try {
            startActivityForResult(WhatsApp.addIntent(this, pack, client), WHATSAPP_REQUEST)
        } catch (_: ActivityNotFoundException) {
            message("WhatsApp is unavailable on this device.")
        } catch (_: SecurityException) {
            message("WhatsApp didn’t allow the pack transfer.")
        }
    }

    private fun savedImage(pack: SavedPack, filename: String): ByteArray =
        android.os.ParcelFileDescriptor.AutoCloseInputStream(store.open(pack.id, filename))
            .use { it.readLimited(StickerRules.ANIMATED_LIMIT) }

    private fun stickerGrid(tags: List<List<String>>, bytes: (Int) -> ByteArray) {
        val current = screen
        tags.indices.chunked(3).forEach { indices ->
            val line = row()
            for (index in indices) {
                val tile = column().apply {
                    background = surface(WHITE)
                    gravity = Gravity.CENTER
                    minimumHeight = dp(104)
                    setPadding(dp(4), dp(8), dp(4), dp(8))
                }
                val image = object : ImageView(this) {
                    override fun onDetachedFromWindow() {
                        (drawable as? Animatable)?.stop()
                        super.onDetachedFromWindow()
                    }
                }.apply {
                    scaleType = ImageView.ScaleType.FIT_CENTER
                    contentDescription = "Sticker ${index + 1}"
                }
                val caption = label(tags[index].joinToString(" "), 14, MUTED).apply {
                    gravity = Gravity.CENTER
                }
                tile.addView(image, LinearLayout.LayoutParams(-1, dp(76)))
                tile.addView(caption)
                line.addView(tile, LinearLayout.LayoutParams(0, -2, 1f).apply {
                    marginEnd = dp(6)
                    bottomMargin = dp(6)
                })
                previews.execute {
                    if (screen != current) return@execute
                    val drawable = runCatching { StickerImages.preview(bytes(index)) }.getOrNull()
                    runOnUiThread {
                        if (screen == current && !isDestroyed) {
                            if (drawable != null) {
                                image.setImageDrawable(drawable)
                                (drawable as? Animatable)?.start()
                            } else {
                                image.contentDescription = "Sticker ${index + 1} unavailable"
                                caption.setText(R.string.preview_unavailable)
                            }
                        }
                    }
                }
            }
            repeat(3 - indices.size) { line.addView(View(this), LinearLayout.LayoutParams(0, 1, 1f)) }
            body.addView(line)
        }
    }

    private fun <T> work(
        title: String, task: () -> T, failure: (String) -> Unit = ::message, done: (T) -> Unit,
    ) {
        if (progress != null) return
        currentFocus?.let { getSystemService(InputMethodManager::class.java).hideSoftInputFromWindow(it.windowToken, 0) }
        message("")
        val overlay = FrameLayout(this).apply {
            setBackgroundColor(0x550F291E)
            isClickable = true
            isFocusableInTouchMode = true
            addView(column().apply {
                gravity = Gravity.CENTER
                setPadding(dp(22), dp(18), dp(22), dp(18))
                background = surface(WHITE)
                addView(ProgressBar(this@MainActivity), LinearLayout.LayoutParams(dp(36), dp(36)))
                addView(label(title, 16, INK).apply { setPadding(0, dp(10), 0, 0) })
            }, FrameLayout.LayoutParams(-2, -2, Gravity.CENTER))
        }
        root.addView(overlay, FrameLayout.LayoutParams(-1, -1))
        scaffold.importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS
        progress = overlay
        overlay.requestFocus()
        overlay.announceForAccessibility(title)
        updateBackCallback()
        worker.execute {
            val result = try {
                Result.success(task())
            } catch (error: Exception) {
                Result.failure(error)
            }
            runOnUiThread {
                if (isDestroyed || isFinishing) return@runOnUiThread
                root.removeView(overlay)
                scaffold.importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_AUTO
                progress = null
                updateBackCallback()
                result.onSuccess(done).onFailure { failure(describe(it)) }
            }
        }
    }

    private fun describe(error: Throwable): String = when (error) {
        is UnknownHostException -> "The service is unreachable. Check your connection and try again."
        is JSONException -> "The server returned an invalid catalog."
        is android.graphics.ImageDecoder.DecodeException -> "The image could not be decoded."
        is ActivityNotFoundException -> "Install a web browser to continue."
        is SignInException, is SessionRejectedException -> error.message ?: "Sign in again."
        is IOException -> error.message?.takeIf { it.startsWith("The server") || it == "Too many requests. Try again later." }
            ?: "Couldn’t read the file or reach the service. Try again."
        is IllegalArgumentException -> error.message ?: "Check the selected images and pack details."
        else -> "The operation couldn’t be completed. Try again."
    }

    private fun message(text: String) {
        status.text = text
        status.visibility = if (text.isEmpty()) View.GONE else View.VISIBLE
        status.setPadding(dp(12), dp(10), dp(12), dp(10))
        status.background = surface(SAGE)
    }

    private fun packCard(title: String, subtitle: String, open: () -> Unit) {
        body.addView(column().apply {
            background = RippleDrawable(ColorStateList.valueOf(SAGE), surface(WHITE), null)
            isClickable = true
            isFocusable = true
            setOnClickListener { open() }
            setPadding(dp(16), dp(14), dp(16), dp(14))
            contentDescription = "$title, $subtitle"
            addView(label(title, 20, INK, bold = true).apply { importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO })
            addView(label(subtitle, 14, MUTED).apply { importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO })
        }, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(8) })
    }

    private fun checkbox(text: String) = CheckBox(this).apply {
        this.text = text
        setTextColor(INK)
        minHeight = dp(48)
    }.also { body.addView(it) }

    private fun formField(title: String, length: Int, hint: String = ""): EditText {
        val field = entry(hint, length).apply { id = View.generateViewId() }
        body.addView(label(title, 15, INK, bold = true).apply {
            labelFor = field.id
            setPadding(0, dp(12), 0, 0)
        })
        body.addView(field)
        return field
    }

    private fun entry(placeholder: String, length: Int, multiline: Boolean = false) = EditText(this).apply {
        hint = placeholder
        inputType = InputType.TYPE_CLASS_TEXT or
            (if (multiline) InputType.TYPE_TEXT_FLAG_MULTI_LINE else InputType.TYPE_TEXT_FLAG_CAP_SENTENCES)
        if (multiline) minLines = 3 else setSingleLine(true)
        textSize = 16f
        setTextColor(INK)
        setHintTextColor(MUTED)
        filters = arrayOf(InputFilter.LengthFilter(length))
    }

    private fun label(value: String, size: Int, color: Int, bold: Boolean = false) = TextView(this).apply {
        text = value
        textSize = size.toFloat()
        setTextColor(color)
        if (bold) typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
    }

    private fun button(title: String, active: Boolean = false, action: () -> Unit) = Button(this).apply {
        text = title
        isAllCaps = false
        textSize = 14f
        setTextColor(if (active) WHITE else INK)
        background = RippleDrawable(ColorStateList.valueOf(if (active) 0x44FFFFFF else 0x33204437),
            surface(if (active) INK else SAGE), null)
        minHeight = dp(48)
        minimumHeight = dp(48)
        setPadding(dp(12), dp(6), dp(12), dp(6))
        layoutParams = LinearLayout.LayoutParams(-2, -2).apply { setMargins(0, dp(4), dp(6), dp(4)) }
        setOnClickListener { action() }
    }

    private fun surface(color: Int) = GradientDrawable().apply {
        setColor(color)
        cornerRadius = dp(14).toFloat()
    }

    private fun column() = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
    private fun row() = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
    private fun dp(value: Int): Int = (value * resources.displayMetrics.density + 0.5f).toInt()

    internal companion object {
        /** Replaced by instrumented tests. */
        var oidcConfig = OidcConfig.of(
            BuildConfig.STICKERS_OIDC_ISSUER, BuildConfig.STICKERS_OIDC_CLIENT_ID, BuildConfig.STICKERS_OIDC_PROJECT_ID,
        )
        const val PAPER = 0xFFF5F2E8.toInt()
        const val SAGE = 0xFFDFE9D9.toInt()
        const val INK = 0xFF204437.toInt()
        const val MUTED = 0xFF486053.toInt()
        const val WHITE = Color.WHITE
        const val SUBMISSION_IMAGE = 100
        const val PERSONAL_IMAGES = 101
        const val TRAY_IMAGE = 102
        const val WHATSAPP_REQUEST = 200
        const val SIGN_IN_REQUEST = 300
        const val SIGN_OUT_REQUEST = 301
    }
}
