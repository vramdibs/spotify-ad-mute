package ru.stabilnoitochka.spotifyadmute

object AdBreak {
    fun isPlayerBreak(text: String): Boolean {
        val lower = text.lowercase()
        val label = "advertisement" in lower || "реклама" in lower || "объявление" in lower
        val timer = "left in the break" in lower || "в паузе" in lower || "перерыв" in lower
        return label && timer
    }

    fun isPlaybackNotice(text: String): Boolean {
        if (isPlayerBreak(text)) {
            return true
        }
        return hasAdLabel(text) && "•" in text
    }

    fun isActivePlaybackBreak(text: String): Boolean {
        return isPlayerBreak(text) || isPlaybackNotice(text)
    }

    fun hasAdLabel(text: String): Boolean {
        val lower = text.lowercase()
        return "advertisement" in lower || "реклама" in lower || "объявление" in lower
    }
}

enum class BreakAction {
    NONE,
    NEXT,
    MUTE,
    MUTE_AND_NEXT,
    RESTORE,
}

class BreakVolume {
    private var remembered: Int? = null
    private var armAt: Long? = null

    fun isHolding(): Boolean {
        return remembered != null
    }

    fun onSample(isBreak: Boolean, nowMs: Long, currentVolume: Int): BreakAction {
        if (!isBreak) {
            armAt = null
            if (remembered != null) {
                return BreakAction.RESTORE
            }
            return BreakAction.NONE
        }
        if (remembered == null) {
            remembered = currentVolume
            armAt = nowMs
            return BreakAction.MUTE_AND_NEXT
        }
        return BreakAction.NONE
    }

    fun takeRemembered(): Int? {
        val value = remembered
        remembered = null
        armAt = null
        return value
    }
}
