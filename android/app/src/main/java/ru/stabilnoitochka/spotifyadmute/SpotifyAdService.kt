package ru.stabilnoitochka.spotifyadmute

import android.accessibilityservice.AccessibilityService
import android.app.Notification
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo

private const val RESTORE_DEBOUNCE_MS = 400L

class WindowPolicy {
    private val volume = BreakVolume()
    private var lastSession = ""
    private var restoredAt: Long? = null

    fun onWindowText(text: String, nowMs: Long, spotifyInFront: Boolean, currentVolume: Int): BreakAction {
        if (!spotifyInFront) {
            return BreakAction.NONE
        }
        if (holdingRestore(nowMs) && AdBreak.isActivePlaybackBreak(text)) {
            return BreakAction.NONE
        }
        return remember(volume.onSample(AdBreak.isActivePlaybackBreak(text), nowMs, currentVolume), nowMs)
    }

    fun onPlaybackText(text: String, nowMs: Long, currentVolume: Int): BreakAction {
        return onNoticeAndSession(text, "", nowMs, currentVolume)
    }

    fun onNoticeAndSession(
        notice: String,
        session: String,
        nowMs: Long,
        currentVolume: Int
    ): BreakAction {
        val noticeAd = notice.isNotEmpty() && AdBreak.isActivePlaybackBreak(notice)
        val sessionBreak = session.isNotEmpty() &&
            (AdBreak.isActivePlaybackBreak(session) || AdBreak.hasAdLabel(session))
        val sessionSong = session.isNotEmpty() && !AdBreak.hasAdLabel(session)
        val sessionChangedToSong = sessionSong && session != lastSession
        if (volume.isHolding() && sessionChangedToSong) {
            lastSession = session
            return remember(volume.onSample(false, nowMs, currentVolume), nowMs)
        }
        if (holdingRestore(nowMs) && noticeAd && !sessionBreak) {
            if (session.isNotEmpty()) {
                lastSession = session
            }
            return BreakAction.NONE
        }
        if (session.isNotEmpty()) {
            lastSession = session
        }
        return remember(volume.onSample(noticeAd || sessionBreak, nowMs, currentVolume), nowMs)
    }

    private fun holdingRestore(nowMs: Long): Boolean {
        val at = restoredAt ?: return false
        return nowMs - at < RESTORE_DEBOUNCE_MS
    }

    private fun remember(action: BreakAction, nowMs: Long): BreakAction {
        if (action == BreakAction.RESTORE) {
            restoredAt = nowMs
        }
        return action
    }

    fun apply(action: BreakAction, currentVolume: Int, writer: (Int) -> Unit) {
        if (action == BreakAction.MUTE || action == BreakAction.MUTE_AND_NEXT) {
            writer(0)
            return
        }
        if (action == BreakAction.RESTORE) {
            val saved = volume.takeRemembered()
            if (saved != null) {
                writer(saved)
            }
        }
    }
}

class SpotifyAdService : AccessibilityService() {
    private var lastEventAt = -1_000L

    override fun onServiceConnected() {
        super.onServiceConnected()
        sampleActiveWindow()
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        if (event == null || event.packageName?.toString() != "com.spotify.music") {
            return
        }
        val now = event.eventTime
        if (now - lastEventAt < 500L && !isBreakEvent(event)) {
            return
        }
        lastEventAt = now
        if (event.eventType == AccessibilityEvent.TYPE_NOTIFICATION_STATE_CHANGED) {
            val text = notificationText(event)
            if (text.isNotEmpty()) {
                MuteController.onNotice(this, text)
            }
            return
        }
        sampleActiveWindow()
    }

    private fun sampleActiveWindow() {
        val root = rootInActiveWindow ?: return
        if (root.packageName?.toString() != "com.spotify.music") {
            return
        }
        val action = MuteController.onWindow(this, collectText(root))
        if (action == BreakAction.NEXT || action == BreakAction.MUTE_AND_NEXT) {
            pressNext(root)
        }
    }

    private fun isBreakEvent(event: AccessibilityEvent): Boolean {
        if (event.eventType == AccessibilityEvent.TYPE_NOTIFICATION_STATE_CHANGED) {
            return AdBreak.isActivePlaybackBreak(notificationText(event))
        }
        val root = rootInActiveWindow ?: return false
        if (root.packageName?.toString() != "com.spotify.music") {
            return false
        }
        return AdBreak.isActivePlaybackBreak(collectText(root))
    }

    private fun notificationText(event: AccessibilityEvent): String {
        val parts = ArrayList<String>()
        val lines = event.text
        if (lines != null) {
            for (line in lines) {
                val value = line?.toString()
                if (!value.isNullOrEmpty()) {
                    parts.add(value)
                }
            }
        }
        val notification = event.parcelableData as? Notification
        val extras = notification?.extras
        if (extras != null) {
            val keys = arrayOf(
                Notification.EXTRA_TITLE,
                Notification.EXTRA_TEXT,
                Notification.EXTRA_SUB_TEXT,
                Notification.EXTRA_BIG_TEXT
            )
            for (key in keys) {
                val value = extras.getCharSequence(key)?.toString()
                if (!value.isNullOrEmpty()) {
                    parts.add(value)
                }
            }
        }
        return parts.joinToString(" ")
    }

    override fun onInterrupt() {
        MuteController.restore(this)
    }

    override fun onDestroy() {
        MuteController.restore(this)
        super.onDestroy()
    }

    private fun pressNext(root: AccessibilityNodeInfo) {
        for (label in arrayOf("Next", "Далее", "Следующий")) {
            val nodes = root.findAccessibilityNodeInfosByText(label)
            if (nodes.isNotEmpty()) {
                nodes[0].performAction(AccessibilityNodeInfo.ACTION_CLICK)
                return
            }
        }
    }

    private fun collectText(node: AccessibilityNodeInfo): String {
        val parts = ArrayList<String>()
        appendText(node, parts)
        return parts.joinToString(" ")
    }

    private fun appendText(node: AccessibilityNodeInfo, parts: MutableList<String>) {
        val value = node.text?.toString()
        if (!value.isNullOrEmpty()) {
            parts.add(value)
        }
        for (index in 0 until node.childCount) {
            val child = node.getChild(index) ?: continue
            appendText(child, parts)
        }
    }
}
