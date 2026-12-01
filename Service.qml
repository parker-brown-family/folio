import QtQuick
import Quickshell
import Quickshell.Io

// Folio as an Omarchy service plugin: keeps folio.py serving on
// 127.0.0.1:7316 for as long as the shell runs, and stops it when the plugin is
// disabled or the shell exits.
//
// Folio can also run as its own systemd unit (install.sh). When that, or
// anything else, already holds the port, folio.py exits with PORT_BUSY and this
// checks again once a minute instead of fighting for it, so the plugin takes
// over if the other server goes away.
Item {
  id: root

  property var shell: null
  property var manifest: null

  readonly property string pluginDir: decodeURIComponent(String(Qt.resolvedUrl(".")).replace(/^(file|qs):\/\//, "").replace(/\/$/, ""))

  readonly property int portBusy: 3          // folio.py's exit code when the port is taken
  readonly property int busyRetryMs: 60000
  readonly property int healthyRunMs: 60000  // a run this long resets the crash backoff
  readonly property int maxBackoffMs: 60000

  property int crashes: 0
  property double startedAt: 0
  property bool stopping: false
  property bool reportedBusy: false

  function start() {
    if (root.stopping || server.running) return
    root.startedAt = Date.now()
    server.running = true
  }

  function retryIfIdle() {
    if (root.stopping || server.running || retry.running) return
    root.crashes += 1
    retry.interval = Math.min(root.maxBackoffMs, 2000 * Math.pow(2, root.crashes - 1))
    console.warn("folio: server did not start; trying again in " + Math.round(retry.interval / 1000) + " s")
    retry.restart()
  }

  Process {
    id: server
    command: ["python3", root.pluginDir + "/folio.py", "serve"]
    workingDirectory: root.pluginDir

    stderr: SplitParser {
      onRead: function(line) { console.warn("folio: " + line) }
    }

    // A process that never starts (python3 missing, the folder mid-update)
    // stops running without an exited signal. Check after the signals settle
    // and treat it as a crash, unless onExited has already scheduled a retry.
    onRunningChanged: if (!running) Qt.callLater(root.retryIfIdle)

    onExited: function(exitCode, exitStatus) {
      if (root.stopping) return
      if (exitCode === root.portBusy) {
        if (!root.reportedBusy) console.info("folio: its port is already served; checking again each minute")
        root.reportedBusy = true
        root.crashes = 0
        retry.interval = root.busyRetryMs
      } else {
        root.reportedBusy = false
        root.crashes = Date.now() - root.startedAt >= root.healthyRunMs ? 1 : root.crashes + 1
        retry.interval = Math.min(root.maxBackoffMs, 2000 * Math.pow(2, root.crashes - 1))
        console.warn("folio: server exited (" + exitCode + "); restarting in " + Math.round(retry.interval / 1000) + " s")
      }
      retry.restart()
    }
  }

  Timer {
    id: retry
    repeat: false
    onTriggered: root.start()
  }

  Component.onCompleted: root.start()

  Component.onDestruction: {
    root.stopping = true
    retry.stop()
    if (server.running) server.running = false
  }
}
