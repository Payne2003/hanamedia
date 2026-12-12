import QtQuick

Rectangle {
    id: root
    color: HanaTokens.bg
    clip: true

    readonly property int headerW: TimelineCtrl.headerWidth
    readonly property int rulerH: TimelineCtrl.rulerHeight
    readonly property int notesH: TimelineCtrl.notesHeight
    readonly property int trackH: TimelineCtrl.trackHeight
    readonly property real laneWidth: Math.max(width - headerW, TimelineCtrl.totalWidth - headerW)
    readonly property real playheadLaneX: Math.max(0, TimelineCtrl.playhead * TimelineCtrl.pxPerSec)

    // ================= 1. LEFT FIXED COLUMN (Header Corner + Notes Label + Track Headers) =================
    Rectangle {
        id: leftCol
        x: 0
        y: 0
        width: root.headerW
        height: parent.height
        color: HanaTokens.panel
        z: 10

        // Top-left Timecode/Track corner
        Rectangle {
            x: 0; y: 0
            width: parent.width; height: root.rulerH
            color: "#14161B"
            Text {
                anchors.verticalCenter: parent.verticalCenter
                anchors.left: parent.left
                anchors.leftMargin: 10
                text: "TRACKS"
                color: HanaTokens.textSecondary
                font.family: HanaTokens.fontUi
                font.pixelSize: 10
                font.weight: Font.Bold
                font.letterSpacing: 1.2
            }
            Rectangle {
                anchors.bottom: parent.bottom
                width: parent.width; height: 1
                color: HanaTokens.border
            }
        }

        // Notes lane header
        Rectangle {
            x: 0; y: root.rulerH
            width: parent.width; height: root.notesH
            color: "#15171D"
            Row {
                anchors.verticalCenter: parent.verticalCenter
                anchors.left: parent.left
                anchors.leftMargin: 10
                spacing: 6
                Image {
                    width: 12; height: 12
                    source: TimelineCtrl.noteIconUri
                    sourceSize: Qt.size(24, 24)
                    anchors.verticalCenter: parent.verticalCenter
                }
                Text {
                    text: "Ghi chú"
                    color: HanaTokens.warning
                    font.family: HanaTokens.fontUi
                    font.pixelSize: 11
                    font.weight: Font.DemiBold
                }
            }
            Rectangle {
                anchors.bottom: parent.bottom
                width: parent.width; height: 1
                color: HanaTokens.border
            }
        }

        // Synchronized vertical track headers
        Item {
            x: 0
            y: root.rulerH + root.notesH
            width: parent.width
            height: parent.height - y
            clip: true

            Column {
                y: -laneFlick.contentY
                width: parent.width

                Repeater {
                    model: TimelineCtrl.trackModel
                    delegate: Rectangle {
                        width: root.headerW
                        height: root.trackH
                        color: index % 2 === 0 ? HanaTokens.panel : "#15171D"

                        // Left track kind accent strip
                        Rectangle {
                            x: 0; y: 4
                            width: 3; height: parent.height - 8
                            radius: 1.5
                            color: trackAccent
                            opacity: isVisible ? 0.9 : 0.3
                        }

                        Row {
                            anchors.verticalCenter: parent.verticalCenter
                            anchors.left: parent.left
                            anchors.leftMargin: 10
                            spacing: 6
                            Image {
                                width: 14; height: 14
                                source: trackIconUri
                                sourceSize: Qt.size(28, 28)
                                anchors.verticalCenter: parent.verticalCenter
                                opacity: isVisible ? 1.0 : 0.4
                            }
                            Text {
                                text: trackName
                                width: 76
                                elide: Text.ElideRight
                                color: isVisible ? HanaTokens.textPrimary : HanaTokens.textDisabled
                                font.family: HanaTokens.fontUi
                                font.pixelSize: 11
                                font.weight: Font.DemiBold
                                anchors.verticalCenter: parent.verticalCenter
                            }
                        }

                        // Track Visibility / Lock / Mute Lucide Icon toggles
                        Row {
                            anchors.verticalCenter: parent.verticalCenter
                            anchors.right: parent.right
                            anchors.rightMargin: 6
                            spacing: 3

                            // Visibility toggle
                            Rectangle {
                                width: 20; height: 20; radius: 4
                                color: !isVisible ? HanaTokens.surface : (visMa.containsMouse ? HanaTokens.surfaceHover : "transparent")
                                border.width: !isVisible ? 1 : 0
                                border.color: HanaTokens.border
                                Image {
                                    anchors.centerIn: parent
                                    width: 12; height: 12
                                    source: eyeIconUri
                                    sourceSize: Qt.size(24, 24)
                                }
                                MouseArea {
                                    id: visMa
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: TimelineCtrl.toggleVisible(trackId)
                                }
                            }

                            // Lock toggle
                            Rectangle {
                                width: 20; height: 20; radius: 4
                                color: isLocked ? "#3A171C" : (lockMa.containsMouse ? HanaTokens.surfaceHover : "transparent")
                                border.width: isLocked ? 1 : 0
                                border.color: HanaTokens.error
                                Image {
                                    anchors.centerIn: parent
                                    width: 12; height: 12
                                    source: lockIconUri
                                    sourceSize: Qt.size(24, 24)
                                }
                                MouseArea {
                                    id: lockMa
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: TimelineCtrl.toggleLock(trackId)
                                }
                            }

                            // Mute toggle
                            Rectangle {
                                width: 20; height: 20; radius: 4
                                color: isMuted ? "#382811" : (muteMa.containsMouse ? HanaTokens.surfaceHover : "transparent")
                                border.width: isMuted ? 1 : 0
                                border.color: HanaTokens.warning
                                Image {
                                    anchors.centerIn: parent
                                    width: 12; height: 12
                                    source: muteIconUri
                                    sourceSize: Qt.size(24, 24)
                                }
                                MouseArea {
                                    id: muteMa
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: TimelineCtrl.toggleMute(trackId)
                                }
                            }
                        }

                        Rectangle {
                            anchors.bottom: parent.bottom
                            width: parent.width; height: 1
                            color: HanaTokens.border
                        }
                    }
                }
            }
        }

        // Right divider of Track Header column
        Rectangle {
            anchors.right: parent.right
            width: 1; height: parent.height
            color: HanaTokens.border
        }
    }

    // ================= 2. TOP FIXED RULER & NOTES BAR (Synced Horizontally with Flickable) =================
    Item {
        id: topSyncedBar
        x: root.headerW
        y: 0
        width: parent.width - root.headerW
        height: root.rulerH + root.notesH
        clip: true
        z: 8

        Item {
            x: -laneFlick.contentX
            width: root.laneWidth
            height: parent.height

            // Time Ruler background
            Rectangle {
                x: 0; y: 0
                width: parent.width; height: root.rulerH
                color: "#121419"

                Repeater {
                    model: TimelineCtrl.rulerTicks
                    delegate: Item {
                        x: modelData.xPx
                        y: 0
                        width: 1
                        height: root.rulerH
                        visible: (x >= laneFlick.contentX - 80) && (x <= laneFlick.contentX + laneFlick.width + 80)

                        Rectangle {
                            x: 0; y: root.rulerH - 8
                            width: 1; height: 8
                            color: HanaTokens.borderStrong
                        }
                        Text {
                            x: 4; y: 5
                            text: modelData.label
                            color: HanaTokens.textSecondary
                            font.family: HanaTokens.fontMono
                            font.pixelSize: 10
                        }
                    }
                }

                // AI Highlight markers
                Repeater {
                    model: TimelineCtrl.highlightsList
                    delegate: Rectangle {
                        x: modelData.xPx - 3.5
                        y: root.rulerH - 9
                        width: 7; height: 7; radius: 3.5
                        color: HanaTokens.primary
                    }
                }

                Rectangle {
                    anchors.bottom: parent.bottom
                    width: parent.width; height: 1
                    color: HanaTokens.border
                }

                MouseArea {
                    anchors.fill: parent
                    cursorShape: Qt.PointingHandCursor
                    onPressed: (mouse) => TimelineCtrl.scrubLaneX(mouse.x)
                    onPositionChanged: (mouse) => {
                        if (pressed) TimelineCtrl.scrubLaneX(mouse.x)
                    }
                }
            }

            // Notes Lane
            Rectangle {
                x: 0; y: root.rulerH
                width: parent.width; height: root.notesH
                color: "#14161C"

                Repeater {
                    model: TimelineCtrl.notesList
                    delegate: Rectangle {
                        x: modelData.xPx - 8
                        y: 3
                        width: 16; height: 18; radius: 4
                        color: modelData.resolved ? HanaTokens.surface : HanaTokens.warning
                        border.width: 1
                        border.color: HanaTokens.bg
                        Text {
                            anchors.centerIn: parent
                            text: modelData.resolved ? "v" : "!"
                            color: modelData.resolved ? HanaTokens.textSecondary : "#101114"
                            font.family: HanaTokens.fontMono
                            font.pixelSize: 10
                            font.bold: true
                        }
                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: TimelineCtrl.clickNote(modelData.noteId)
                        }
                    }
                }

                Rectangle {
                    anchors.bottom: parent.bottom
                    width: parent.width; height: 1
                    color: HanaTokens.border
                }
            }
        }
    }

    // ================= 3. VIRTUALIZED / VIEWPORT-CULLED MULTI-TRACK LANE FLICKABLE =================
    Flickable {
        id: laneFlick
        x: root.headerW
        y: root.rulerH + root.notesH
        width: parent.width - root.headerW
        height: parent.height - y
        contentWidth: root.laneWidth
        contentHeight: Math.max(height, trackRepeater.count * root.trackH + 12)
        boundsBehavior: Flickable.StopAtBounds
        interactive: false  // mouse drags belong to clips & playhead; wheel scrolls smoothly
        clip: true
        onContentXChanged: TimelineCtrl.updateViewport(contentX, width)
        onWidthChanged: TimelineCtrl.updateViewport(contentX, width)

        WheelHandler {
            onWheel: (event) => {
                if (event.modifiers & Qt.ShiftModifier || Math.abs(event.angleDelta.x) > Math.abs(event.angleDelta.y)) {
                    var dx = event.angleDelta.x !== 0 ? event.angleDelta.x : event.angleDelta.y;
                    laneFlick.contentX = Math.max(0, Math.min(Math.max(0, laneFlick.contentWidth - laneFlick.width), laneFlick.contentX - dx * 0.8));
                } else {
                    laneFlick.contentY = Math.max(0, Math.min(Math.max(0, laneFlick.contentHeight - laneFlick.height), laneFlick.contentY - event.angleDelta.y * 0.6));
                }
            }
        }

        // Empty track area click -> clear selection & scrub playhead; right-click -> context menu
        MouseArea {
            anchors.fill: parent
            acceptedButtons: Qt.LeftButton | Qt.RightButton
            onPressed: (mouse) => {
                if (mouse.button === Qt.RightButton) {
                    var idx = Math.max(0, Math.min(trackRepeater.count - 1, Math.floor(mouse.y / root.trackH)));
                    var gp = mapToGlobal(mouse.x, mouse.y);
                    TimelineCtrl.requestContextMenu("", "V1", mouse.x, gp.x, gp.y);
                    return;
                }
                TimelineCtrl.clearSelection();
                TimelineCtrl.scrubLaneX(mouse.x);
            }
            onPositionChanged: (mouse) => {
                if (pressed && (mouse.buttons & Qt.LeftButton)) {
                    TimelineCtrl.scrubLaneX(mouse.x);
                }
            }
        }

        Column {
            id: tracksColumn
            width: root.laneWidth

            Repeater {
                id: trackRepeater
                model: TimelineCtrl.trackModel

                delegate: Rectangle {
                    id: trackRow
                    readonly property int rowIndex: index
                    width: root.laneWidth
                    height: root.trackH
                    color: index % 2 === 0 ? "#12141A" : HanaTokens.bg

                    Rectangle {
                        anchors.bottom: parent.bottom
                        width: parent.width; height: 1
                        color: HanaTokens.border
                    }

                    // Clips on this track (Viewport-culled!)
                    Repeater {
                        model: clipsList
                        delegate: Rectangle {
                            id: clipBox
                            property bool draggingBody: false
                            property bool trimmingLeft: false
                            property bool trimmingRight: false
                            property real dragBaseX: modelData.xPx
                            property real dragBaseW: modelData.widthPx
                            property real dragTrackOffsetY: 0

                            x: (draggingBody || trimmingLeft) ? dragBaseX : modelData.xPx
                            y: 4 + (draggingBody ? dragTrackOffsetY : 0)
                            width: (trimmingLeft || trimmingRight) ? dragBaseW : modelData.widthPx
                            height: root.trackH - 8
                            radius: HanaTokens.radiusSm
                            z: (draggingBody || trimmingLeft || trimmingRight) ? 50 : (modelData.isSelected ? 10 : 1)

                            readonly property bool inViewport: (x + width >= laneFlick.contentX - 180) && (x <= laneFlick.contentX + laneFlick.width + 180)
                            readonly property string clipThumbUri: modelData.thumbUri || ""
                            color: modelData.fillColor
                            opacity: modelData.isMuted ? 0.45 : 0.96
                            border.width: modelData.isSelected ? 2 : 1
                            border.color: modelData.isSelected ? HanaTokens.primary : modelData.accentColor
                            clip: true

                            Behavior on border.color {
                                ColorAnimation { duration: 140 }
                            }

                            // Real Video/Image Filmstrip Thumbnail (async, viewport-culled)
                            Row {
                                x: 2; y: 15
                                height: Math.max(10, parent.height - 17)
                                spacing: 1
                                visible: clipBox.inViewport && clipBox.clipThumbUri !== "" && (modelData.kind === "video" || modelData.kind === "image")
                                Repeater {
                                    model: clipBox.inViewport && clipBox.clipThumbUri !== "" ? Math.min(18, Math.max(1, Math.ceil(clipBox.width / 46))) : 0
                                    delegate: Image {
                                        width: 45
                                        height: Math.max(10, clipBox.height - 17)
                                        source: clipBox.clipThumbUri
                                        fillMode: Image.PreserveAspectCrop
                                        asynchronous: true
                                        cache: true
                                    }
                                }
                            }

                            // Real Audio Waveform Canvas (viewport-culled, zero fake random bars)
                            Canvas {
                                id: wfCanvas
                                x: 3; y: 16
                                width: Math.max(4, parent.width - 6)
                                height: Math.max(8, parent.height - 19)
                                visible: clipBox.inViewport && modelData.kind === "audio" && modelData.waveform.length > 0
                                onVisibleChanged: if (visible) requestPaint()
                                onWidthChanged: if (visible) requestPaint()
                                onPaint: {
                                    var ctx = getContext("2d");
                                    ctx.clearRect(0, 0, width, height);
                                    var wf = modelData.waveform;
                                    if (!wf || wf.length === 0) return;
                                    ctx.fillStyle = modelData.accentColor;
                                    var n = wf.length;
                                    var step = width / n;
                                    var barW = Math.max(1.5, step * 0.62);
                                    var mid = height / 2.0;
                                    for (var i = 0; i < n; i++) {
                                        var bh = Math.max(2.0, wf[i] * height * 0.9);
                                        ctx.fillRect(i * step, mid - bh / 2.0, barW, bh);
                                    }
                                }
                            }

                            // Top label strip inside clip
                            Rectangle {
                                x: 0; y: 0
                                width: parent.width; height: 15
                                color: "#B0101114"
                                Text {
                                    anchors.verticalCenter: parent.verticalCenter
                                    anchors.left: parent.left
                                    anchors.leftMargin: 6
                                    anchors.right: parent.right
                                    anchors.rightMargin: 6
                                    text: modelData.label
                                    elide: Text.ElideRight
                                    color: HanaTokens.textPrimary
                                    font.family: HanaTokens.fontUi
                                    font.pixelSize: 10
                                    font.weight: Font.DemiBold
                                }
                            }

                            // Keyframe diamond markers
                            Repeater {
                                model: modelData.keyframes
                                delegate: Rectangle {
                                    x: modelData - 3.5
                                    y: clipBox.height - 9
                                    width: 7; height: 7
                                    rotation: 45
                                    color: "#FCD34D"
                                    border.width: 1
                                    border.color: "#101114"
                                }
                            }

                            // Selection Trim Grips
                            Rectangle {
                                visible: modelData.isSelected && clipBox.width > 22
                                x: 0; y: 4
                                width: 4; height: parent.height - 8
                                radius: 2
                                color: "#FFFFFF"
                            }
                            Rectangle {
                                visible: modelData.isSelected && clipBox.width > 22
                                x: parent.width - 4; y: 4
                                width: 4; height: parent.height - 8
                                radius: 2
                                color: "#FFFFFF"
                            }

                            // Body Move & Click MouseArea
                            MouseArea {
                                id: bodyMa
                                anchors.fill: parent
                                anchors.leftMargin: clipBox.width > 24 ? 7 : 0
                                anchors.rightMargin: clipBox.width > 24 ? 7 : 0
                                acceptedButtons: Qt.LeftButton | Qt.RightButton
                                hoverEnabled: true
                                cursorShape: modelData.isLocked ? Qt.ForbiddenCursor : (pressed ? Qt.ClosedHandCursor : Qt.OpenHandCursor)

                                property real pressGlobalX: 0
                                property real pressGlobalY: 0

                                onPressed: (mouse) => {
                                    TimelineCtrl.selectClip(modelData.clipId, (mouse.modifiers & Qt.ControlModifier) !== 0);
                                    if (mouse.button === Qt.RightButton) {
                                        var gp = mapToGlobal(mouse.x, mouse.y);
                                        TimelineCtrl.requestContextMenu(modelData.clipId, modelData.trackId, clipBox.x + mouse.x, gp.x, gp.y);
                                        return;
                                    }
                                    if (!modelData.isLocked) {
                                        var pt = mapToItem(tracksColumn, mouse.x, mouse.y);
                                        pressGlobalX = pt.x;
                                        pressGlobalY = pt.y;
                                        clipBox.dragBaseX = modelData.xPx;
                                        clipBox.dragTrackOffsetY = 0;
                                        clipBox.draggingBody = true;
                                    }
                                }
                                onPositionChanged: (mouse) => {
                                    if (clipBox.draggingBody && pressed) {
                                        var pt = mapToItem(tracksColumn, mouse.x, mouse.y);
                                        var candX = Math.max(0, modelData.xPx + (pt.x - pressGlobalX));
                                        clipBox.dragBaseX = TimelineCtrl.computeSnappedLaneX(modelData.clipId, candX);
                                        clipBox.dragTrackOffsetY = pt.y - pressGlobalY;
                                    }
                                }
                                onReleased: (mouse) => {
                                    if (clipBox.draggingBody) {
                                        clipBox.draggingBody = false;
                                        var targetIdx = trackRow.rowIndex + Math.round(clipBox.dragTrackOffsetY / root.trackH);
                                        clipBox.dragTrackOffsetY = 0;
                                        if (Math.abs(clipBox.dragBaseX - modelData.xPx) > 0.5 || targetIdx !== trackRow.rowIndex) {
                                            TimelineCtrl.commitMoveFromQml(modelData.clipId, clipBox.dragBaseX, targetIdx);
                                        } else {
                                            TimelineCtrl.clearSnapGuide();
                                        }
                                    }
                                }
                            }

                            // Left Trim Handle
                            MouseArea {
                                x: 0; y: 0
                                width: clipBox.width > 24 ? 7 : 0
                                height: parent.height
                                enabled: !modelData.isLocked && clipBox.width > 24
                                cursorShape: Qt.SizeHorCursor
                                property real startColX: 0
                                onPressed: (mouse) => {
                                    TimelineCtrl.selectClip(modelData.clipId, false);
                                    startColX = mapToItem(tracksColumn, mouse.x, mouse.y).x;
                                    clipBox.dragBaseX = modelData.xPx;
                                    clipBox.dragBaseW = modelData.widthPx;
                                    clipBox.trimmingLeft = true;
                                }
                                onPositionChanged: (mouse) => {
                                    if (clipBox.trimmingLeft && pressed) {
                                        var curX = mapToItem(tracksColumn, mouse.x, mouse.y).x;
                                        var rightEdge = modelData.xPx + modelData.widthPx;
                                        var cand = Math.max(0, Math.min(rightEdge - 10, modelData.xPx + (curX - startColX)));
                                        var snapped = TimelineCtrl.computeSnappedLaneX(modelData.clipId, cand);
                                        clipBox.dragBaseX = Math.min(snapped, rightEdge - 10);
                                        clipBox.dragBaseW = Math.max(10, rightEdge - clipBox.dragBaseX);
                                    }
                                }
                                onReleased: {
                                    if (clipBox.trimmingLeft) {
                                        clipBox.trimmingLeft = false;
                                        if (Math.abs(clipBox.dragBaseX - modelData.xPx) > 0.5) {
                                            TimelineCtrl.commitTrimFromQml(modelData.clipId, clipBox.dragBaseX, clipBox.dragBaseW);
                                        } else {
                                            TimelineCtrl.clearSnapGuide();
                                        }
                                    }
                                }
                            }

                            // Right Trim Handle
                            MouseArea {
                                x: parent.width - 7; y: 0
                                width: clipBox.width > 24 ? 7 : 0
                                height: parent.height
                                enabled: !modelData.isLocked && clipBox.width > 24
                                cursorShape: Qt.SizeHorCursor
                                property real startColX: 0
                                onPressed: (mouse) => {
                                    TimelineCtrl.selectClip(modelData.clipId, false);
                                    startColX = mapToItem(tracksColumn, mouse.x, mouse.y).x;
                                    clipBox.dragBaseX = modelData.xPx;
                                    clipBox.dragBaseW = modelData.widthPx;
                                    clipBox.trimmingRight = true;
                                }
                                onPositionChanged: (mouse) => {
                                    if (clipBox.trimmingRight && pressed) {
                                        var curX = mapToItem(tracksColumn, mouse.x, mouse.y).x;
                                        var candEnd = Math.max(modelData.xPx + 10, modelData.xPx + modelData.widthPx + (curX - startColX));
                                        var snappedEnd = TimelineCtrl.computeSnappedLaneX(modelData.clipId, candEnd);
                                        clipBox.dragBaseW = Math.max(10, snappedEnd - modelData.xPx);
                                    }
                                }
                                onReleased: {
                                    if (clipBox.trimmingRight) {
                                        clipBox.trimmingRight = false;
                                        if (Math.abs(clipBox.dragBaseW - modelData.widthPx) > 0.5) {
                                            TimelineCtrl.commitTrimFromQml(modelData.clipId, modelData.xPx, clipBox.dragBaseW);
                                        } else {
                                            TimelineCtrl.clearSnapGuide();
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    // ================= 4. MAGNETIC SNAP GUIDE & PLAYHEAD OVERLAY =================
    Item {
        x: root.headerW
        y: 0
        width: parent.width - root.headerW
        height: parent.height
        clip: true
        z: 20

        // Amber Magnetic Snap Guide
        Rectangle {
            visible: TimelineCtrl.snapGuideX >= 0
            x: TimelineCtrl.snapGuideX - laneFlick.contentX
            y: root.rulerH
            width: 1
            height: parent.height - root.rulerH
            color: HanaTokens.warning
        }

        // Playhead Line + Cap
        Item {
            id: playheadOverlay
            x: root.playheadLaneX - laneFlick.contentX
            y: 0
            width: 2
            height: parent.height
            visible: x >= -6 && x <= parent.width + 6

            Rectangle {
                x: -5; y: 2
                width: 12; height: 11; radius: 3
                color: HanaTokens.error
            }
            Rectangle {
                x: 0; y: 10
                width: 2
                height: parent.height - 10
                color: HanaTokens.error
            }
        }
    }
}
