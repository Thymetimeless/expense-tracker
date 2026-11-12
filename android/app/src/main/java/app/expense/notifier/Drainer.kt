package app.expense.notifier

interface Store {
    fun oldest(limit: Int): List<QueuedItem>
    fun remove(id: Long)
    fun count(): Int
}

/** Sends queued notifications oldest first and decides what each answer means. Pure logic, unit tested. */
class Drainer(
    private val store: Store,
    private val send: (String) -> SendResult,
    private val onSent: () -> Unit = {},
    private val onStatus: (String) -> Unit = {},
) {
    enum class Outcome { DONE, RETRY, AUTH_FAILED }

    fun run(): Outcome {
        while (true) {
            val batch = store.oldest(BATCH)
            if (batch.isEmpty()) {
                return Outcome.DONE
            }
            for (item in batch) {
                when (val result = send(item.payload)) {
                    is SendResult.Sent -> {
                        store.remove(item.id)
                        onSent()
                        onStatus("Sent")
                    }
                    is SendResult.Rejected -> {
                        store.remove(item.id)  // the server will never accept this one
                        onStatus("Dropped one: ${result.reason}")
                    }
                    is SendResult.Retry -> {
                        onStatus("Waiting to retry: ${result.reason}")
                        return Outcome.RETRY
                    }
                    is SendResult.AuthFailed -> {
                        onStatus("The server refused the token (${result.status}). Open the app and check it.")
                        return Outcome.AUTH_FAILED
                    }
                }
            }
        }
    }

    companion object {
        const val BATCH = 50
    }
}
