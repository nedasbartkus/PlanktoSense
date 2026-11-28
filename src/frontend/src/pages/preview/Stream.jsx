/* globals MediaMTXWebRTCReader */

import Zoomist from "zoomist"
import "zoomist/css"

import { createSignal, onCleanup, Show } from "solid-js"
import styles from "./Stream.module.css"
import "./reader.js"

import fullscreenIcon from "./fullscreen.svg"
import cameraIcon from "./camera.svg"
import samplePreview from "./preview-sample.jpg"

import { makeUrl, triggerDownload } from "../../helpers.js"

const demoImage = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 360">
  <rect width="640" height="360" fill="#f3f4f6"/>
  <text x="320" y="165" text-anchor="middle" font-family="sans-serif" font-size="24" fill="#52616b">Camera not connected</text>
  <text x="320" y="205" text-anchor="middle" font-family="sans-serif" font-size="16" fill="#68737d">Demo placeholder — no live image captured</text>
</svg>`

export default function Stream(props) {
  let stage
  let zoomist_container
  let loader_container
  let stream_container
  let reader
  let zoomist

  const [streamStatus, setStreamStatus] = createSignal(
    "Connecting to camera…",
  )
  const [streamIsLive, setStreamIsLive] = createSignal(false)
  const [demoZoom, setDemoZoom] = createSignal(1)
  const [captureStatus, setCaptureStatus] = createSignal("")

  const video = (
    <video
      on:loadedmetadata={onVideoLoad}
      class={styles.video}
      muted
      autoplay
      disablepictureinpicture
      preload="auto"
    />
  )

  function onVideoLoad() {
    setStreamIsLive(true)
    setStreamStatus("Live camera")
    stream_container.style.display = "flex"
    loader_container.style.display = "none"
    zoomist = new Zoomist(zoomist_container, {
      slider: true,
      zoomer: true,
      maxScale: 4,
      zoomRatio: 0.1,
    })
  }

  function onStreamError(error) {
    console.error("mediamtx error", error)
    setStreamStatus("Camera offline · showing demo preview")
  }

  const timeout = window.setTimeout(() => {
    if (!streamIsLive()) {
      setStreamStatus("Camera offline · showing demo preview")
    }
  }, 3000)

  try {
    reader = new MediaMTXWebRTCReader({
      url: streamUrl(),
      onError: onStreamError,
      onTrack: (event) => {
        video.srcObject = event.streams[0]
      },
      onDataChannel: (event) => {
        event.channel.binaryType = "arraybuffer"
        event.channel.onmessage = (message) => {
          console.debug("camera data channel message", message.data)
        }
      },
    })
  } catch (error) {
    onStreamError(error)
  }

  onCleanup(() => {
    window.clearTimeout(timeout)
    reader?.close()
    zoomist?.destroy()
  })

  function fullscreen() {
    if (document.fullscreenElement) {
      document.exitFullscreen().catch(reportError)
    } else {
      stage.requestFullscreen({ navigationUI: "hide" }).catch(reportError)
    }
  }

  function reportError(error) {
    console.error(error)
    setCaptureStatus("Could not complete the action.")
  }

  async function takeImage() {
    if (!streamIsLive()) {
      const url = URL.createObjectURL(
        new Blob([demoImage], { type: "image/svg+xml" }),
      )
      const link = document.createElement("a")
      link.href = url
      link.download = "demo-preview.svg"
      link.click()
      window.setTimeout(() => URL.revokeObjectURL(url), 1000)
      setCaptureStatus("Saved demo-preview.svg")
      return
    }

    try {
      const response = await fetch(makeUrl("/api/capture"), {
        method: "POST",
      })
      if (!response.ok) {
        throw new Error(`Capture failed with status ${response.status}`)
      }
      const body = await response.json()
      if (!body.url_jpeg) {
        throw new Error("Capture response did not contain an image URL")
      }
      triggerDownload(body.url_jpeg)
      setCaptureStatus("Image captured")
    } catch (error) {
      console.error("Could not capture preview image", error)
      setCaptureStatus("Capture unavailable · device service not connected")
    }
  }

  function zoomDemo(amount) {
    setDemoZoom((value) => Math.min(2.5, Math.max(0.75, value + amount)))
  }

  return (
    <div class={styles.stage} ref={stage}>
      <div ref={loader_container} class={styles.loader_container}>
        <div class={styles.demo_scene}>
          <div
            class={styles.offline_placeholder}
            style={{ transform: `scale(${demoZoom()})` }}
            role="img"
            aria-label="Sample plankton image; camera is not connected"
          >
            <img class={styles.demo_image} src={samplePreview} alt="" />
            <div class={styles.offline_status}>
              <strong>Camera not connected</strong>
              <span>{streamStatus()}</span>
            </div>
          </div>
        </div>
      </div>

      <div
        ref={stream_container}
        style={{ display: "none" }}
        class={styles.stream_container}
      >
        <div ref={zoomist_container} class="zoomist-container">
          <div class="zoomist-wrapper">
            <div class="zoomist-image">{video}</div>
          </div>
        </div>
      </div>

      <Show when={props.segmentationOverlay}>
        <div class={styles.segmentation_overlay} aria-label="Demo segmentation overlay">
          <span class={styles.segment_one}>Diatom · 94%</span>
          <span class={styles.segment_two}>Particle · 81%</span>
        </div>
      </Show>
      <Show when={props.focusAssist}>
        <div
          class={styles.focus_reticle}
          style={{ top: `${props.focusPosition}%` }}
          aria-hidden="true"
        />
      </Show>
      <Show when={props.spectrometerLed}>
        <span class={styles.led_indicator}>Spectrometer LED on · demo</span>
      </Show>

      <div class={styles.toolbar}>
        <Show when={!streamIsLive()}>
          <button type="button" onClick={() => zoomDemo(-0.25)} title="Zoom out">
            −
          </button>
          <button type="button" onClick={() => zoomDemo(0.25)} title="Zoom in">
            +
          </button>
        </Show>
        <button type="button" onClick={fullscreen} title="Fullscreen">
          {fullscreenIcon}
        </button>
        <button type="button" onClick={takeImage} title="Capture image">
          {cameraIcon}
        </button>
      </div>
      <Show when={captureStatus()}>
        <p class={styles.capture_status} role="status">{captureStatus()}</p>
      </Show>
    </div>
  )
}

function streamUrl() {
  const url = new URL(document.location)
  url.port = 8889
  url.pathname = "/cam/whep"
  return url
}
