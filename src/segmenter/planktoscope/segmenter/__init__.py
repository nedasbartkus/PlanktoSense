# TODO Adjust to Rock 5B

# Copyright (C) 2021 Romain Bazile
#
# This file is part of the PlanktoScope software.
#
# PlanktoScope is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# PlanktoScope is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with PlanktoScope.  If not, see <http://www.gnu.org/licenses/>.

################################################################################
# Practical Libraries
################################################################################

# Logger library compatible with multiprocessing
# Library to get date and time for folder name and filename
import datetime

# Libraries manipulate json format, execute bash commands
import json

import csv
import platform

# Library for starting processes
import multiprocessing
import os

# Library to be able to sleep for a given duration
import time
from uuid import uuid4

import cv2
import numpy as np
import PIL.Image
import skimage.exposure

################################################################################
# Other image processing Libraries
################################################################################
import skimage.measure
from loguru import logger

# Basic planktoscope libraries
import planktoscope.mqtt
import planktoscope.segmenter.database
import planktoscope.segmenter.ecotaxa
import planktoscope.segmenter.encoder
import planktoscope.segmenter.operations


logger.info("planktoscope.segmenter is loaded")


################################################################################
# Main Segmenter class
################################################################################
class SegmenterProcess(multiprocessing.Process):
    """This class contains the main definitions for the segmenter of the PlanktoScope"""

    @logger.catch
    def __init__(self, event, data_path):
        """Initialize the Segmenter class

        Args:
            event (multiprocessing.Event): shutdown event
        """
        super(SegmenterProcess, self).__init__(name="segmenter")

        logger.info("planktoscope.segmenter is initialising")

        self.stop_event = event
        self.__pipe = None
        self.segmenter_client = None
        # Where captured images are saved
        self.__img_path = os.path.join(data_path, "img/")
        # To save export folders
        self.__export_path = os.path.join(data_path, "export/")
        # To save objects to export
        self.__objects_root = os.path.join(data_path, "objects/")
        # To save debug masks
        self.__debug_objects_root = os.path.join(data_path, "clean/")
        self.__ecotaxa_path = os.path.join(self.__export_path, "ecotaxa")
        self.__data_path = data_path
        self.__db_path = planktoscope.segmenter.database.resolve_db_path(data_path)
        # sample sub-folder used under objects/ and clean/
        self.__working_rel_path = ""
        self.__global_metadata = None
        # path for current folder being segmented
        self.__working_path = ""
        # combination of self.__objects_root and actual sample folder name
        self.__working_obj_path = ""
        # combination of self.__ecotaxa_path and actual sample folder name
        self.__working_ecotaxa_path = ""
        # combination of self.__debug_objects_root and actual sample folder name
        self.__working_debug_path = ""
        self.__archive_fn = ""
        self.__process_id = ""
        self.__flat = None
        # DB mode only: {image path: [(x, y, w, h, crop path relative to data)]} filled by the
        # classic pipeline, then written to the `object` table
        self.__collected_objects = None
        self.__current_image_path = None
        self.__classifier = None
        self.__mask_array = None
        self.__mask_to_remove = None
        self.__save_debug_img = True
        self.__process_min_ESD = 20  # microns
        # https://planktoscope.slack.com/archives/C01V5ENKG0M/p1714146253356569
        self.__remove_previous_mask = False
        self._interrupt_requested = False

        # create all base path
        for path in [
            self.__ecotaxa_path,
            self.__objects_root,
            self.__debug_objects_root,
        ]:
            if not os.path.exists(path):
                # create the path!
                os.makedirs(path)

        logger.success("planktoscope.segmenter is initialised and ready to go!")

    def _find_files(self, path, extension):
        for _, _, filenames in os.walk(path, topdown=True):
            if filenames:
                filenames = sorted(filenames)
            return [fn for fn in filenames if fn.endswith(extension)]

    def _manual_median(self, images_array):
        images_array.sort(axis=0)
        return images_array[int(len(images_array) / 2)]

    def _save_image(self, image, path):
        PIL.Image.fromarray(cv2.cvtColor(image, cv2.COLOR_BGR2RGB)).save(path)

    def _save_mask(self, mask, path):
        PIL.Image.fromarray(mask).save(path)

    def _calculate_flat(self, images_list, images_number, images_root_path=None):
        """Calculate a flat image from given list and images number

        Args:
            images_list (string): list of filenames to calculate a flat for
            images_number (int): image number to use, must be odd!
            images_root_path (string, optional): path where to find the images; if None,
                images_list must contain full paths

        Returns:
            image: median of previously sent images
        """
        # TODO make this calculation optional if a flat already exists

        # check to make sure images_number is odd
        if not images_number % 2:
            images_number -= 1

        # make sure image number is smaller than image list
        if images_number > len(images_list):
            logger.error("The image number can't be bigger than the length of the provided list!")
            images_number = len(images_list)

        logger.debug(f"Opening {images_number} images: {images_list[:images_number]}")
        # start = time.monotonic()
        # Read images and build array
        images_array = np.array(
            [
                cv2.imread(
                    os.path.join(images_root_path, images_list[i])
                    if images_root_path
                    else images_list[i]
                )
                for i in range(images_number)
            ]
        )

        # logger.debug(time.monotonic() - start)
        logger.success("Opening images")

        logger.info("Manual median calc")
        # start = time.monotonic()

        self.__flat = self._manual_median(images_array)
        # self.__flat = _numpy_median(images_array)

        # logger.debug(time.monotonic() - start)

        logger.success("Manual median calc")

        # cv2.imshow("flat_color", self.__flat.astype("uint8"))
        # cv2.waitKey(0)

        return self.__flat

    def _open_and_apply_flat(self, filepath, flat_ref):
        logger.info("Opening images")
        start = time.monotonic()
        # logger.debug(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        # Read images
        image = cv2.imread(filepath)
        # print(image)

        # logger.debug(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        # logger.debug(time.monotonic() - start)
        logger.success("Opening images")

        logger.info("Flat calc")
        # start = time.monotonic()
        # logger.debug(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)

        # Correct image
        image = image / self.__flat

        # adding one black pixel top left
        image[0][0] = [0, 0, 0]

        # logger.debug(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        # logger.debug(time.monotonic() - start)

        image = skimage.exposure.rescale_intensity(image, in_range=(0, 1.04), out_range="uint8")
        # logger.debug(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        logger.debug(time.monotonic() - start)
        logger.success("Flat calc")

        # cv2.imshow("img", img.astype("uint8"))
        # cv2.waitKey(0)
        if self.__save_debug_img:
            self._save_image(
                image,
                os.path.join(self.__working_debug_path, "cleaned_image.jpg"),
            )
        return image

    def _create_mask(self, img, debug_saving_path):
        logger.info("Starting the mask creation")

        pipeline = [
            # "adaptative_threshold",
            "simple_threshold",
            "remove_previous_mask" if self.__remove_previous_mask else "no_op",
            "erode",
            "dilate",
            "close",
            "erode2",
        ]

        mask = img

        for i, transformation in enumerate(pipeline):
            function = getattr(
                planktoscope.segmenter.operations, transformation
            )  # Retrieves the actual operation
            mask = function(mask)

            # cv2.imshow(f"mask {transformation}", mask)
            # cv2.waitKey(0)
            if self.__save_debug_img:
                PIL.Image.fromarray(mask).save(
                    os.path.join(debug_saving_path, f"mask_{i}_{transformation}.jpg")
                )

        logger.success("Mask created")
        return mask

    def _get_color_info(self, bgr_img, mask):
        # bgr_mean, bgr_stddev = cv2.meanStdDev(bgr_img, mask=mask)
        # (b_channel, g_channel, r_channel) = cv2.split(bgr_img)
        # quartiles = [0, 0.05, 0.25, 0.50, 0.75, 0.95, 1]
        # b_quartiles = np.quantile(b_channel, quartiles)
        # g_quartiles = np.quantile(g_channel, quartiles)
        # r_quartiles = np.quantile(r_channel, quartiles)
        hsv_img = cv2.cvtColor(bgr_img, cv2.COLOR_BGR2HSV)
        (h_channel, s_channel, v_channel) = cv2.split(hsv_img)
        # hsv_mean, hsv_stddev = cv2.meanStdDev(hsv_img, mask=mask)
        h_mean = np.mean(h_channel, where=mask)
        s_mean = np.mean(s_channel, where=mask)
        v_mean = np.mean(v_channel, where=mask)
        h_stddev = np.std(h_channel, where=mask)
        s_stddev = np.std(s_channel, where=mask)
        v_stddev = np.std(v_channel, where=mask)
        # TODO #103 Add skewness and kurtosis calculation (with scipy) here
        # using https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.skew.html#scipy.stats.skew
        # and https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.kurtosis.html#scipy.stats.kurtosis
        # h_quartiles = np.quantile(h_channel, quartiles)
        # s_quartiles = np.quantile(s_channel, quartiles)
        # v_quartiles = np.quantile(v_channel, quartiles)
        return {
            # "object_MeanRedLevel": bgr_mean[2][0],
            # "object_MeanGreenLevel": bgr_mean[1][0],
            # "object_MeanBlueLevel": bgr_mean[0][0],
            # "object_StdRedLevel": bgr_stddev[2][0],
            # "object_StdGreenLevel": bgr_stddev[1][0],
            # "object_StdBlueLevel": bgr_stddev[0][0],
            # "object_minRedLevel": r_quartiles[0],
            # "object_Q05RedLevel": r_quartiles[1],
            # "object_Q25RedLevel": r_quartiles[2],
            # "object_Q50RedLevel": r_quartiles[3],
            # "object_Q75RedLevel": r_quartiles[4],
            # "object_Q95RedLevel": r_quartiles[5],
            # "object_maxRedLevel": r_quartiles[6],
            # "object_minGreenLevel": g_quartiles[0],
            # "object_Q05GreenLevel": g_quartiles[1],
            # "object_Q25GreenLevel": g_quartiles[2],
            # "object_Q50GreenLevel": g_quartiles[3],
            # "object_Q75GreenLevel": g_quartiles[4],
            # "object_Q95GreenLevel": g_quartiles[5],
            # "object_maxGreenLevel": g_quartiles[6],
            # "object_minBlueLevel": b_quartiles[0],
            # "object_Q05BlueLevel": b_quartiles[1],
            # "object_Q25BlueLevel": b_quartiles[2],
            # "object_Q50BlueLevel": b_quartiles[3],
            # "object_Q75BlueLevel": b_quartiles[4],
            # "object_Q95BlueLevel": b_quartiles[5],
            # "object_maxBlueLevel": b_quartiles[6],
            "MeanHue": h_mean,
            "MeanSaturation": s_mean,
            "MeanValue": v_mean,
            "StdHue": h_stddev,
            "StdSaturation": s_stddev,
            "StdValue": v_stddev,
            # "object_minHue": h_quartiles[0],
            # "object_Q05Hue": h_quartiles[1],
            # "object_Q25Hue": h_quartiles[2],
            # "object_Q50Hue": h_quartiles[3],
            # "object_Q75Hue": h_quartiles[4],
            # "object_Q95Hue": h_quartiles[5],
            # "object_maxHue": h_quartiles[6],
            # "object_minSaturation": s_quartiles[0],
            # "object_Q05Saturation": s_quartiles[1],
            # "object_Q25Saturation": s_quartiles[2],
            # "object_Q50Saturation": s_quartiles[3],
            # "object_Q75Saturation": s_quartiles[4],
            # "object_Q95Saturation": s_quartiles[5],
            # "object_maxSaturation": s_quartiles[6],
            # "object_minValue": v_quartiles[0],
            # "object_Q05Value": v_quartiles[1],
            # "object_Q25Value": v_quartiles[2],
            # "object_Q50Value": v_quartiles[3],
            # "object_Q75Value": v_quartiles[4],
            # "object_Q95Value": v_quartiles[5],
            # "object_maxValue": v_quartiles[6],
        }

    def _extract_metadata_from_regionprop(self, prop, pixel_size_um=None):
        """Extract morphological metadata from a scikit-image regionprop.

        Args:
            prop: scikit-image regionprop object
            pixel_size_um (float or None): pixel size in µm/pixel (process_pixel).
                If provided, linear measurements are in µm and area measurements in µm².
                If None, all measurements remain in pixel units.
        """
        # Scale factors: linear (µm/px) and area (µm²/px²)
        px = pixel_size_um if pixel_size_um and pixel_size_um > 0 else 1.0
        px2 = px * px

        return {
            "label": prop.label,
            # width of the smallest rectangle enclosing the object (µm if calibrated)
            "width": (prop.bbox[3] - prop.bbox[1]) * px,
            # height of the smallest rectangle enclosing the object (µm if calibrated)
            "height": (prop.bbox[2] - prop.bbox[0]) * px,
            # X coordinates of the top left point of the smallest rectangle enclosing the object (pixels)
            "bx": prop.bbox[1],
            # Y coordinates of the top left point of the smallest rectangle enclosing the object (pixels)
            "by": prop.bbox[0],
            # Width of the bounding box (pixels). Companion to bx/by/x/y for
            # consumers that draw in pixel space (e.g. the audit visualizer);
            # `width` above is in µm when calibrated for EcoTaxa compatibility.
            "bw": prop.bbox[3] - prop.bbox[1],
            # Height of the bounding box (pixels). See `bw` above.
            "bh": prop.bbox[2] - prop.bbox[0],
            # circularity : (4∗π ∗Area)/Perim^2 — dimensionless ratio, unaffected by scaling
            "circ.": (4 * np.pi * prop.filled_area) / prop.perimeter**2,
            # Surface area of the object excluding holes (µm² if calibrated)
            "area_exc": prop.area * px2,
            # Surface area of the object (µm² if calibrated)
            "area": prop.filled_area * px2,
            # Percentage of object’s surface area that is comprised of holes — dimensionless
            "%area": 1 - (prop.area / prop.filled_area),
            # Primary axis of the best fitting ellipse for the object (µm if calibrated)
            "major": prop.major_axis_length * px,
            # Secondary axis of the best fitting ellipse for the object (µm if calibrated)
            "minor": prop.minor_axis_length * px,
            # Y position of the center of gravity of the object (pixels)
            "y": prop.centroid[0],
            # X position of the center of gravity of the object (pixels)
            "x": prop.centroid[1],
            # The area of the smallest convex polygon enclosing the object (µm² if calibrated)
            "convex_area": prop.convex_area * px2,
            # The length of the outside boundary of the object (µm if calibrated)
            "perim.": prop.perimeter * px,
            # major/minor — dimensionless ratio
            "elongation": np.divide(prop.major_axis_length, prop.minor_axis_length),
            # perim/area_exc — units: 1/µm if calibrated (scales as 1/px)
            "perimareaexc": prop.perimeter / prop.area * (1.0 / px),
            # perim/major — dimensionless ratio
            "perimmajor": prop.perimeter / prop.major_axis_length,
            # (4 ∗ π ∗ Area_exc)/perim^2 — dimensionless ratio
            "circex": np.divide(4 * np.pi * prop.area, prop.perimeter**2),
            # Angle between the primary axis and a line parallel to the x-axis of the image
            "angle": prop.orientation / np.pi * 180 + 90,
            # Bounding box area (µm² if calibrated)
            "bounding_box_area": prop.bbox_area * px2,
            "eccentricity": prop.eccentricity,
            # Equivalent spherical diameter (µm if calibrated)
            "equivalent_diameter": prop.equivalent_diameter * px,
            "euler_number": prop.euler_number,
            # extent — dimensionless ratio (area / bounding_box_area)
            "extent": prop.extent,
            "local_centroid_col": prop.local_centroid[1],
            "local_centroid_row": prop.local_centroid[0],
            # solidity — dimensionless ratio (area / convex_area)
            "solidity": prop.solidity,
        }

    def _slice_image(self, img, name, mask, start_count=0):
        """Slice a given image using give mask

        Args:
            img (img array): Image to slice
            name (string): name of the original image
            mask (mask binary array): mask to use slice with
            start_count (int, optional): count start to number the objects, so each one is unique. Defaults to 0.

        Returns:
            tuple: (Number of saved objects, original number of objects before size filtering)
        """

        def __augment_slice(dim_slice, max_dims, size=10):
            # transform tuple in list
            dim_slice = list(dim_slice)
            # dim_slice[0] is the vertical component
            # dim_slice[1] is the horizontal component
            # dim_slice[1].start,dim_slice[0].start is the top left corner
            for i in range(2):
                if dim_slice[i].start < size:
                    dim_slice[i] = slice(0, dim_slice[i].stop)
                else:
                    dim_slice[i] = slice(dim_slice[i].start - size, dim_slice[i].stop)

            # dim_slice[1].stop,dim_slice[0].stop is the bottom right corner
            for i in range(2):
                if dim_slice[i].stop + size == max_dims[i]:
                    dim_slice[i] = slice(dim_slice[i].start, max_dims[i])
                else:
                    dim_slice[i] = slice(dim_slice[i].start, dim_slice[i].stop + size)

            # transform back list in tuple
            dim_slice = tuple(dim_slice)
            return dim_slice

        labels, nlabels = skimage.measure.label(mask, return_num=True)
        regionprops = skimage.measure.regionprops(labels)

        # Convert min ESD threshold from µm to pixels for filtering
        # process_min_ESD is in µm; equivalent_diameter_area from regionprops is in pixels
        pixel_size = self.__global_metadata.get("process_pixel", None)
        try:
            pixel_size = float(pixel_size) if pixel_size is not None else None
        except (ValueError, TypeError):
            pixel_size = None
        if pixel_size and pixel_size > 0:
            min_esd_pixels = self.__process_min_ESD / pixel_size
        else:
            # No calibration: assume process_min_ESD is already in pixels (legacy behavior)
            min_esd_pixels = self.__process_min_ESD
            logger.warning(
                f"No valid process_pixel calibration — using min ESD of {min_esd_pixels} as pixels"
            )
        logger.debug(
            f"Min ESD filter: {self.__process_min_ESD} µm = {min_esd_pixels:.1f} px "
            f"(process_pixel={pixel_size})"
        )

        regionprops_filtered = [
            region for region in regionprops if region.equivalent_diameter_area >= min_esd_pixels
        ]
        object_number = len(regionprops_filtered)
        logger.debug(f"Found {nlabels} labels, or {object_number} after size filtering")

        for i, region in enumerate(regionprops_filtered):
            region.label = i + start_count

            # Publish the object_id to via MQTT to Node-RED
            self.segmenter_client.client.publish(
                "status/segmenter/object_id",
                f'{{"object_id":"{region.label}"}}',
            )

            # First extract to get all the metadata about the image
            obj_image = img[region.slice]
            colors = self._get_color_info(obj_image, region.filled_image)
            # Convert pixel measurements to physical units (µm / µm²) using process_pixel calibration
            pixel_size_um = self.__global_metadata.get("process_pixel", None)
            if pixel_size_um is not None:
                try:
                    pixel_size_um = float(pixel_size_um)
                except (ValueError, TypeError):
                    logger.warning(
                        f"Invalid process_pixel value: {pixel_size_um}, measurements will be in pixels"
                    )
                    pixel_size_um = None
            if pixel_size_um is None or pixel_size_um <= 0:
                logger.warning(
                    "No valid process_pixel calibration found — measurements will be in pixel units"
                )
                pixel_size_um = None
            else:
                # Flag that physical unit conversion was applied (for downstream consumers)
                self.__global_metadata["process_pixel_applied"] = True
            metadata = self._extract_metadata_from_regionprop(region, pixel_size_um=pixel_size_um)

            # Calculate focus measure for this object. Scale- and contrast-
            # invariant (Laplacian-energy / gradient-energy over the edge band);
            # the object mask restricts it to the object so background in the
            # bounding box doesn't dilute the score.
            blur_laplacian = planktoscope.segmenter.operations.calculate_blur(
                obj_image, mask=region.filled_image
            )
            metadata["blur_laplacian"] = blur_laplacian

            # Record the threshold value used to segment this image
            threshold_value = planktoscope.segmenter.operations.get_last_threshold_value()
            if threshold_value is not None:
                metadata["threshold"] = threshold_value

            # External contour polygon in full-frame pixel coords, for the audit
            # visualizer. Compact JSON list of [x, y] points; consumers can parse
            # it with JSON.parse.
            obj_contours, _ = cv2.findContours(
                np.uint8(region.filled_image),
                mode=cv2.RETR_EXTERNAL,
                method=cv2.CHAIN_APPROX_SIMPLE,
            )
            if obj_contours:
                min_row, min_col = region.bbox[0], region.bbox[1]
                poly = obj_contours[0].reshape(-1, 2)
                metadata["contour"] = json.dumps(
                    [[int(p[0] + min_col), int(p[1] + min_row)] for p in poly]
                )

            # Second extract to get a bigger image for saving
            obj_image = img[__augment_slice(region.slice, labels.shape, 10)]
            object_id = f"{name}_{i}"
            object_fn = os.path.join(self.__working_obj_path, f"{object_id}.jpg")

            self._save_image(obj_image, object_fn)

            if self.__collected_objects is not None and self.__current_image_path:
                self.__collected_objects.setdefault(self.__current_image_path, []).append(
                    (
                        int(metadata["bx"]),
                        int(metadata["by"]),
                        int(metadata["bw"]),
                        int(metadata["bh"]),
                        os.path.relpath(object_fn, self.__data_path),
                    )
                )

            if self.__save_debug_img:
                self._save_mask(
                    region.filled_image,
                    os.path.join(self.__working_debug_path, f"obj_{i}_mask.jpg"),
                )

            object_metadata = {
                "name": f"{object_id}",
                "metadata": {**metadata, **colors},
            }

            # publish metrics about the found object
            self.segmenter_client.client.publish(
                "status/segmenter/metric",
                json.dumps(object_metadata, cls=planktoscope.segmenter.encoder.NpEncoder),
            )

            if "objects" in self.__global_metadata:
                self.__global_metadata["objects"].append(object_metadata)
            else:
                self.__global_metadata.update({"objects": [object_metadata]})

        if self.__save_debug_img:
            if object_number:
                for region in regionprops_filtered:
                    tagged_image = cv2.drawMarker(
                        img,
                        (int(region.centroid[1]), int(region.centroid[0])),
                        (0, 0, 255),
                        cv2.MARKER_CROSS,
                    )
                    tagged_image = cv2.rectangle(
                        tagged_image,
                        pt1=region.bbox[-3:-5:-1],
                        pt2=region.bbox[-1:-3:-1],
                        color=(150, 0, 200),
                        thickness=1,
                    )
                    contours, hierarchy = cv2.findContours(
                        np.uint8(region.image),
                        mode=cv2.RETR_TREE,  # RETR_FLOODFILL or RETR_EXTERNAL
                        method=cv2.CHAIN_APPROX_NONE,
                    )
                    tagged_image = cv2.drawContours(
                        tagged_image,
                        contours,
                        -1,
                        (238, 130, 238),
                        thickness=1,
                        offset=(region.bbox[1], region.bbox[0]),
                    )
                self._save_image(
                    tagged_image,
                    os.path.join(self.__working_debug_path, "tagged.jpg"),
                )
            else:
                self._save_image(
                    img,
                    os.path.join(self.__working_debug_path, "tagged.jpg"),
                )
        return (object_number, len(regionprops))

    def _check_for_stop(self):
        """Check if a stop request arrived via MQTT during the pipeline.

        Idempotent — once True, stays True until segment_list() resets it.
        """
        if self._interrupt_requested:
            return True
        if self.segmenter_client.new_message_received():
            peek = self.segmenter_client.msg
            if peek and peek.get("payload", {}).get("action") == "stop":
                logger.info("Stop requested during active segmentation")
                self.segmenter_client.read_message()
                self._interrupt_requested = True
                return True
        return False

    def _pipe(self, ecotaxa_export, image_paths=None):
        if image_paths is None:
            logger.info("Finding images")
            filenames = self._find_files(self.__working_path, ("JPG", "jpg", "JPEG", "jpeg"))
            images_list = [os.path.join(self.__working_path, fn) for fn in filenames or []]
        else:
            images_list = list(image_paths)

        logger.debug(f"Images found are {images_list}")
        images_count = len(images_list)
        if images_count == 0:
            logger.error(
                "There is no image to run the segmentation on. Please check your selection."
            )
            raise FileNotFoundError
        else:
            logger.debug(f"We found {images_count} images, good luck!")

        first_start = time.monotonic()
        self.__mask_to_remove = None
        # average = 0
        total_objects = 0
        average_objects = 0
        recalculate_flat = True
        # TODO check image list here to find if a flat exists
        # we recalculate the flat every 10 pictures
        if recalculate_flat:
            recalculate_flat = False
            self.segmenter_client.client.publish(
                "status/segmenter", '{"status":"Calculating flat"}'
            )
            if images_count < 10:
                self._calculate_flat(images_list[0:images_count], images_count)
            else:
                self._calculate_flat(images_list[0:10], 10)

            if self.__save_debug_img:
                self._save_image(
                    self.__flat,
                    os.path.join(self.__working_debug_path, "flat_color.jpg"),
                )

        average_time = 0

        # TODO here would be a good place to parallelize the computation
        for i, image_path in enumerate(images_list):
            if self._check_for_stop():
                break
            filename = os.path.basename(image_path)
            self.__current_image_path = image_path
            name = os.path.splitext(filename)[0]

            # Publish the object_id to via MQTT to Node-RED
            self.segmenter_client.client.publish(
                "status/segmenter",
                f'{{"status":"Segmenting image {filename}, image {i + 1}/{images_count}"}}',
            )

            # we recalculate the flat if the heuristics detected we should
            if recalculate_flat:  # not i % 10 and i < (images_count - 10)
                recalculate_flat = False
                if len(images_list) == 10:
                    # We are too close to the end of the list, take the previous 10 images instead of the next 10
                    flat = self._calculate_flat(images_list, 10)
                elif i > (len(images_list) - 11):
                    # We are too close to the end of the list, take the previous 10 images instead of the next 10
                    flat = self._calculate_flat(images_list[i - 10 : i], 10)
                else:
                    flat = self._calculate_flat(images_list[i : i + 10], 10)  # noqa: F841
                if self.__save_debug_img:
                    self._save_image(
                        self.__flat,
                        os.path.join(
                            os.path.dirname(self.__working_debug_path),
                            f"flat_color_{i}.jpg",
                        ),
                    )

            self.__working_debug_path = os.path.join(
                self.__debug_objects_root,
                self.__working_rel_path,
                name,
            )

            logger.debug(f"The debug objects path is {self.__working_debug_path}")
            # Create the debug objects path if needed
            if self.__save_debug_img:
                # create the path!
                os.makedirs(self.__working_debug_path, exist_ok=True)

            start = time.monotonic()
            logger.info(f"Starting work on {name}, image {i + 1}/{images_count}")

            img = self._open_and_apply_flat(image_path, self.__flat)

            # logger.debug(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
            # logger.debug(time.monotonic() - start)

            # start = time.monotonic()
            # logger.debug(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)

            mask = self._create_mask(img, self.__working_debug_path)

            # logger.debug(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
            # logger.debug(time.monotonic() - start)

            # start = time.monotonic()
            # logger.debug(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)

            objects_count, _ = self._slice_image(img, name, mask, total_objects)
            total_objects += objects_count
            # Simple heuristic to detect a movement of the flow cell and a change in the resulting flat
            # TODO: this heuristic should be improved or removed if deemed unnecessary
            if average_objects != 0 and objects_count > average_objects + 20:
                # FIXME: this should force a new slice of the current image
                logger.debug(
                    f"We need to recalculate a flat since we have {objects_count} new objects instead of the average of {average_objects}"
                )
                recalculate_flat = True
            average_objects = (average_objects * i + objects_count) / (i + 1)

            # logger.debug(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
            # logger.debug(time.monotonic() - start)
            delay = time.monotonic() - start
            average_time = (average_time * i + delay) / (i + 1)
            logger.success(
                f"Work on {name} is OVER! Done in {delay}s, average time is {average_time}s, average number of objects is {average_objects}"
            )
            logger.success(
                f"We also found {objects_count} objects in this image, at a rate of {objects_count / delay} objects per second"
            )
            logger.success(f"So far we found {total_objects} objects")

        total_duration = (time.monotonic() - first_start) / 60
        logger.success(
            f"{images_count} images done in {total_duration} minutes, or an average of {average_time}s per image or {total_duration * 60 / images_count}s per image"
        )
        logger.success(
            f"We also found {total_objects} objects, or an average of {total_objects / (total_duration * 60)}objects per second"
        )

        if ecotaxa_export:
            if "objects" in self.__global_metadata:
                if planktoscope.segmenter.ecotaxa.ecotaxa_export(
                    self.__archive_fn,
                    self.__global_metadata,
                    self.__working_obj_path,
                    keep_files=True,
                ):
                    logger.success("Ecotaxa archive export completed for this folder")
                else:
                    logger.error("The ecotaxa export could not be completed")
            else:
                logger.info("There are no objects to export")
        else:
            logger.info("We are not creating the ecotaxa output archive for this folder")

        # cleanup
        # we're done free some mem
        self.__flat = None

    def segment_all(self, paths: list, force=False, ecotaxa_export=True, segmentationType='classic'):
        """Starts the segmentation in all the folders given recursively

        Args:
            paths (list): path list to recursively explore.
            force (bool, optional): force the rework on all paths given. Defaults to False.
            ecotaxa_export (bool, optional): generates ecotaxa export data. Defaults to True.
        """
        img_paths = []
        for path in paths:
            for x in os.walk(path):
                if x[0] not in img_paths:
                    img_paths.append(x[0])
        self.segment_list(img_paths, force, ecotaxa_export, segmentationType)

    def segment_list(self, path_list: list, force=False, ecotaxa_export=True, segmentationType='classic'):
        """Starts the segmentation in the folders given

        Args:
            paths (list): path list to recursively explore.
            force (bool, optional): force the rework on all paths given. Defaults to False.
            ecotaxa_export (bool, optional): generates ecotaxa export data. Defaults to True.
        """
        logger.info(f"The pipeline will be run in {len(path_list)} directories")
        logger.debug(f"Those are {path_list}")

        self._begin_run()
        exception = None

        for path in path_list:
            if self._check_for_stop():
                logger.info("Stop honored — skipping remaining paths")
                break
            logger.debug(f"{path}: Checking for the presence of metadata.json")
            if os.path.exists(os.path.join(path, "metadata.json")):
                # The file exists, let's check if we force or not
                # we also need to check for the presence of done.txt in each folder
                logger.debug(f"{path}: Checking for the presence of done.txt or forcing({force})")
                if os.path.exists(os.path.join(path, "done.txt")) and not force:
                    logger.debug(f"Moving to the next folder, {path} has already been segmented")
                else:
                    # forcing, let's gooooo
                    try:
                        self.segment_path(path, ecotaxa_export, segmentationType)
                    except Exception as e:
                        logger.error(f"There was an error while segmenting {path}")
                        exception = e
            else:
                logger.debug(f"Moving to the next folder, {path} has no metadata.json")
        self._finish_run(exception)

    def _set_classic_process_metadata(self):
        """Record the classic pipeline operations (EcoTaxa process_* fields)."""
        self.__global_metadata["process_1st_operation"] = {
            "type": "remove_background",
            "parameters": {"type": "flat"},
        }
        self.__global_metadata["process_2nd_operation"] = {
            "type": "simple_threshold",
            "parameters": {"algorithm": "THRESH_TRIANGLE"},
        }
        self.__global_metadata["process_3rd_operation"] = {
            "type": "remove_previous_mask" if self.__remove_previous_mask else "no_op",
            "parameters": {},
        }
        self.__global_metadata["process_4th_operation"] = {
            "type": "erode",
            "parameters": {"kernel_size": 2, "kernel_shape": "rectangle"},
        }
        self.__global_metadata["process_5th_operation"] = {
            "type": "dilate",
            "parameters": {"kernel_size": 8, "kernel_shape": "ellipse"},
        }
        self.__global_metadata["process_6th_operation"] = {
            "type": "close",
            "parameters": {"kernel_size": 8, "kernel_shape": "ellipse"},
        }
        self.__global_metadata["process_7th_operation"] = {
            "type": "erode",
            "parameters": {"kernel_size": 8, "kernel_shape": "ellipse"},
        }

    def _begin_run(self):
        # Drain any stop/garbage messages buffered between runs and reset the
        # interrupt flag so a stale click from a previous run can't kill this one.
        while self.segmenter_client.new_message_received():
            self.segmenter_client.read_message()
        self._interrupt_requested = False

        self.__process_uuid = str(uuid4())

        if self.__process_id == "":
            self.__process_id = self.__process_uuid

        logger.info(f"The process_uuid of this run is {self.__process_uuid}")
        logger.info(f"The process_id of this run is {self.__process_id}")

    def _finish_run(self, exception):
        if exception is None:
            # Publish "Interrupted" if user-stopped, otherwise "Done"
            status = "Interrupted" if self._interrupt_requested else "Done"
            self.segmenter_client.client.publish("status/segmenter", f'{{"status":"{status}"}}')
        else:
            self.segmenter_client.client.publish(
                "status/segmenter",
                f'{{"status":"An exception was raised during the segmentation: {exception}."}}',
            )
        # Reset process_id
        self.__process_id = ""

    def segment_images(
        self, image_ids, ecotaxa_export=True, segmentationType="classic", classify=False
    ):
        """Segments the images selected by their database image_id

        Args:
            image_ids (list[int]): image_id values from the `image` table
            ecotaxa_export (bool, optional): generates ecotaxa export data. Defaults to True.
            segmentationType (str, optional): classic / ML-segmentation / both.
            classify (bool, optional): classify the resulting objects with the ML classifier.
        """
        logger.info(f"The pipeline will be run on {len(image_ids)} images from the database")
        self._begin_run()
        try:
            if segmentationType not in ("classic", "ML-segmentation", "both"):
                raise ValueError(f"Unknown segmentationType {segmentationType!r}")
            images = planktoscope.segmenter.database.get_images(
                self.__db_path, image_ids, self.__data_path
            )
        except Exception as e:
            logger.exception("Could not load the selected images")
            self._finish_run(e)
            return

        # The flat-field median stacks images, so every image in a run must share one
        # resolution: group by (sample, resolution) and segment each group separately.
        groups = {}
        exception = None
        for image in images:
            try:
                with PIL.Image.open(image["path"]) as opened:
                    size = opened.size
            except Exception as e:
                logger.exception(f"Could not open image {image['image_id']} at {image['path']}")
                exception = e
                continue
            groups.setdefault((image["sample_id"], size), []).append(image)

        sizes_per_sample = {}
        for sample_id, size in groups:
            sizes_per_sample.setdefault(sample_id, set()).add(size)

        for (sample_id, size), group_images in groups.items():
            if self._check_for_stop():
                logger.info("Stop honored — skipping remaining groups")
                break
            sample = f"sample_{sample_id}"
            if len(sizes_per_sample[sample_id]) > 1:
                sample = f"{sample}_{size[0]}x{size[1]}"
                logger.warning(
                    f"Sample {sample_id} has several image resolutions, segmenting {sample} on its own"
                )
            try:
                self._segment_sample_images(
                    sample, size, group_images, ecotaxa_export, segmentationType, classify
                )
            except Exception as e:
                logger.exception(f"There was an error while segmenting {sample}")
                exception = e
        self._finish_run(exception)

    def _segment_sample_images(
        self, sample, size, images, ecotaxa_export, segmentationType, classify=False
    ):
        image_paths = [image["path"] for image in images]
        missing = [p for p in image_paths if not os.path.isfile(p)]
        if missing:
            raise FileNotFoundError(f"Image files missing on disk: {missing[:5]}")

        acquisition = f"{sample}_acq"
        first = images[0]
        width, height = size

        self.__global_metadata = {
            "sample_project": "PlanktoSense",
            "sample_id": sample,
            "sample_location": first["location"],
            "sample_total_volume": first["volume"],
            "acq_id": acquisition,
            "acq_instrument": "PlanktoSense",
            "acq_instrument_id": first["device_id"],
            "acq_nb_frame": len(images),
            "acq_camera_resolution": f"{width}x{height}",
            "object_depth_min": first["depth"],
            "object_depth_max": first["depth"],
            "process_datetime": datetime.datetime.utcnow().isoformat(),
            "process_uuid": self.__process_uuid,
            "process_id": f"PlanktoSense_{sample}_{self.__process_id}",
        }
        try:
            taken = datetime.datetime.fromisoformat(
                first["sample_timestamp"].replace("Z", "+00:00")
            )
            self.__global_metadata["object_date"] = taken.strftime("%Y%m%d")
            self.__global_metadata["object_time"] = taken.strftime("%H%M%S")
        except (ValueError, AttributeError):
            logger.warning(f"Unparseable sample timestamp {first['sample_timestamp']!r}")

        # same naming rule as segment_path: acq_id starts with "<sample>_", so the suffix is "acq"
        self.__archive_fn = os.path.join(self.__ecotaxa_path, f"ecotaxa_{sample}_acq.zip")
        self.__working_rel_path = sample
        self.__working_obj_path = os.path.join(self.__objects_root, sample)
        self.__working_debug_path = os.path.join(self.__debug_objects_root, sample)
        for path in (self.__working_obj_path, self.__working_debug_path):
            os.makedirs(path, exist_ok=True)

        # A new segmentation replaces the objects (and predictions) of these images
        image_ids = [image["image_id"] for image in images]
        planktoscope.segmenter.database.clear_objects(self.__db_path, image_ids)

        # Segmentation type switch
        if segmentationType in ("ML-segmentation", "both"):
            from ML_segmenter import predict

            image_id_by_path = {image["path"]: image["image_id"] for image in images}
            results = predict.predict(image_paths, objects_dir=self.__working_obj_path)
            for image_path, objects in results.items():
                rows = [
                    (*o["bbox"], os.path.relpath(o["path"], self.__data_path)) for o in objects
                ]
                planktoscope.segmenter.database.replace_objects(
                    self.__db_path, image_id_by_path[image_path], rows, replace=False
                )
                logger.info(f"Saved {len(rows)} ML objects for {os.path.basename(image_path)}")
        if segmentationType in ("classic", "both"):
            self._set_classic_process_metadata()
            self.__collected_objects = {}
            try:
                self._pipe(ecotaxa_export, image_paths)
                image_id_by_path = {image["path"]: image["image_id"] for image in images}
                for image_path, rows in self.__collected_objects.items():
                    planktoscope.segmenter.database.replace_objects(
                        self.__db_path, image_id_by_path[image_path], rows, replace=False
                    )
            finally:
                self.__collected_objects = None
                self.__current_image_path = None

        if classify:
            objects = planktoscope.segmenter.database.get_objects(
                self.__db_path, image_ids, self.__data_path
            )
            self.classify(
                objects, os.path.join(self.__data_path, "classifications", f"{sample}.csv")
            )

    def classify(self, objects, csv_path):
        """Classify segmented objects with the ML classifier (ML_classifier/predict.py).

        Writes the predicted classes to a CSV file and stores them in the `prediction` table.

        Args:
            objects (list[dict]): rows from database.get_objects (object_id, image_id, path, ...)
            csv_path (str): CSV file to write

        Returns:
            list[dict]: one result per classified object
        """
        if not objects:
            logger.warning("No objects to classify")
            return []

        self.segmenter_client.client.publish(
            "status/segmenter", f'{{"status":"Classifying {len(objects)} objects"}}'
        )
        if self.__classifier is None:
            from ML_classifier.predict import PlanktonUNet

            # NPU model on the Rock (aarch64), ONNX model everywhere else (laptops)
            default_model = (
                "unet_multitask.rknn" if platform.machine() == "aarch64" else "unet_multitask.onnx"
            )
            model_file = os.environ.get("ML_CLASSIFIER_MODEL") or os.path.join(
                os.path.dirname(os.path.abspath(__file__)),
                "..",
                "..",
                "ML_classifier",
                default_model,
            )
            self.__classifier = PlanktonUNet(os.path.normpath(model_file))

        model_name, model_version = "PlanktoScope-UNet-multitask", "v1"
        results = []
        for obj in objects:
            crop = cv2.imread(obj["path"], cv2.IMREAD_COLOR)
            if crop is None:
                logger.warning(f"Could not read object crop {obj['path']}, skipping")
                continue
            prediction = self.__classifier(crop)
            results.append(
                {
                    "object_id": obj["object_id"],
                    "image_id": obj["image_id"],
                    "path": obj["path_on_disk"],
                    "label": prediction["label"],
                    "best_guess": prediction["best_guess"],
                    "confidence": prediction["confidence"],
                    "unsure": prediction["unsure"],
                }
            )

        os.makedirs(os.path.dirname(csv_path), exist_ok=True)
        with open(csv_path, "w", newline="", encoding="utf-8") as csv_file:
            writer = csv.DictWriter(
                csv_file,
                fieldnames=[
                    "object_id",
                    "image_id",
                    "path",
                    "label",
                    "best_guess",
                    "confidence",
                    "unsure",
                    "model_name",
                    "model_version",
                ],
            )
            writer.writeheader()
            for result in results:
                writer.writerow(
                    {**result, "model_name": model_name, "model_version": model_version}
                )

        planktoscope.segmenter.database.add_predictions(
            self.__db_path,
            [
                (r["object_id"], r["label"], r["confidence"], model_name, model_version)
                for r in results
            ],
        )
        logger.success(f"Classified {len(results)} objects, results in {csv_path}")
        return results

    def segment_path(self, path, ecotaxa_export, segmentationType='classic'):
        """Starts the segmentation in the given path

        Args:
            path (string): path of folder to do segmentation in
        """
        logger.info(f"Loading the metadata file for {path}")
        with open(os.path.join(path, "metadata.json"), "r") as config_file:
            self.__global_metadata = json.load(config_file)
            logger.debug(f"Configuration loaded is {self.__global_metadata}")

        # Remove all the key,value pairs that don't start with acq, sample, object, process, or calibration (for Ecotaxa)
        self.__global_metadata = dict(
            filter(
                lambda item: item[0].startswith(
                    ("acq", "sample", "object", "process", "calibration")
                ),
                self.__global_metadata.items(),
            )
        )

        project = self.__global_metadata["sample_project"].replace(" ", "_")
        sample = self.__global_metadata["sample_id"].replace(" ", "_")
        acquisition = self.__global_metadata["acq_id"].replace(" ", "_")
        date = datetime.datetime.utcnow().isoformat()

        self.__global_metadata["process_datetime"] = date
        self.__global_metadata["process_uuid"] = self.__process_uuid
        self.__global_metadata["process_id"] = f"{project}_{sample}_{self.__process_id}"

        # TODO Make this dynamic: if we change operations order and/or parameters, we need to make this evolve.
        # switch case here -nedasbartkus

        if segmentationType == 'ML-segmentation' or segmentationType == 'both':
            from ML_segmenter import predict

            predict.predict(path)
        if segmentationType == 'classic' or segmentationType == 'both':
            self._set_classic_process_metadata()


        # Define the name of the .zip file that will contain the images and the .tsv table for EcoTaxa.
        # acq_id is built downstream of sample_id (the imager directory layout
        # produces acq_id = "<sample_id>_<suffix>"), so naively joining them
        # duplicates the sample_id; strip the redundant prefix when present.
        # Lowercase `ecotaxa_` prefix — EcoTaxa rejects archives starting with capital E.
        if acquisition.startswith(sample + "_"):
            acq_suffix = acquisition[len(sample) + 1 :]
        else:
            acq_suffix = acquisition
        self.__archive_fn = os.path.join(
            self.__ecotaxa_path,
            # TODO #102 sanitize the filename to remove potential problems with spaces and special characters
            f"ecotaxa_{sample}_{acq_suffix}.zip",
        )

        self.__working_path = path

        # recreate the subfolder img architecture of this folder inside objects
        # when we split the working path with the base img path, we get the date/sample architecture back
        # os.path.relpath("/home/pi/data/img/2020-10-17/5/5","/home/pi/data/img/") => '2020-10-17/5/5'

        sample_path = os.path.relpath(self.__working_path, self.__img_path)
        self.__working_rel_path = sample_path

        logger.debug(f"base obj path is {self.__objects_root}")
        logger.debug(f"sample path is {sample_path}")

        self.__working_obj_path = os.path.join(self.__objects_root, sample_path)

        logger.debug(f"The working objects path is {self.__working_obj_path}")

        self.__working_debug_path = os.path.join(self.__debug_objects_root, sample_path)

        logger.debug(f"The debug objects path is {self.__working_debug_path}")

        # Create the paths
        for path in [self.__working_obj_path, self.__working_debug_path]:
            if not os.path.exists(path):
                # create the path!
                os.makedirs(path)

        logger.debug(f"The archive folder is {self.__archive_fn}")

        logger.info(f"Starting the pipeline in {path}")

        try:
            self._pipe(ecotaxa_export)
        except Exception as e:
            logger.exception(f"There was an error in the pipeline {e}")
            raise e

        if self._interrupt_requested:
            logger.info(f"Pipeline interrupted by user for {path}, not marking as done")
        else:
            # Add file 'done' to path to mark the folder as already segmented
            with open(os.path.join(self.__working_path, "done.txt"), "w") as done_file:
                done_file.writelines(datetime.datetime.utcnow().isoformat())
            logger.info(f"Pipeline has been run for {path}")

        return True


    @logger.catch
    def treat_message(self):
        if not self.segmenter_client.new_message_received():
            return
        logger.info("We received a new message")
        last_message = self.segmenter_client.msg["payload"]
        logger.debug(last_message)
        self.segmenter_client.read_message()

        action = last_message.get("action", "") if isinstance(last_message, dict) else ""
        if action == "list_images":
            # {"action":"list_images"}
            self._publish_image_list()
        elif action == "segment":
            # {"action":"segment"} or {"action":"segment","image_ids":[1,2,3]}
            self._handle_segment(last_message)
        elif action == "stop":
            logger.info("The segmentation has been interrupted.")
            self.segmenter_client.client.publish("status/segmenter", '{"status":"Interrupted"}')
        elif action == "update_config":
            logger.error("We can't update the configuration while we are segmenting.")
            self.segmenter_client.client.publish("status/segmenter", '{"status":"Busy"}')
        elif action != "":
            logger.warning(f"We did not understand the received request {last_message}")

    def _publish_image_list(self):
        """Publish the images in the database on status/segmenter/images"""
        try:
            payload = {"images": planktoscope.segmenter.database.list_images(self.__db_path)}
        except Exception as e:
            logger.exception("Could not list the images in the database")
            payload = {"images": [], "error": str(e)}
        self.segmenter_client.client.publish("status/segmenter/images", json.dumps(payload), qos=1)

    def _handle_segment(self, message):
        settings = message.get("settings", {})
        # force rework of already done folder
        force = settings.get("force", False)
        # parse folders recursively starting from the given parameter
        recursive = settings.get("recursive", True)
        # generate ecotaxa output archive
        ecotaxa_export = settings.get("ecotaxa", True)
        # set segmentation to: classic / ML-segmentation / both
        segmentationType = settings.get("segmentationType", "classic")
        # keep debug images
        self.__save_debug_img = settings.get("keep", True)
        if "process_id" in settings:
            self.__process_id = settings["process_id"]
        self.__process_min_ESD = settings.get("process_min_ESD", 20)
        self.__remove_previous_mask = settings.get("remove_previous_mask", False)

        # Publish the status "Started" to via MQTT to Node-RED
        self.segmenter_client.client.publish("status/segmenter", '{"status":"Started"}')

        image_ids = message.get("image_ids")
        if image_ids is not None:
            self.segment_images(
                image_ids, ecotaxa_export, segmentationType, bool(settings.get("classify", False))
            )
            return

        path = message.get("path")
        if not path:
            self.segment_all([self.__img_path], force, ecotaxa_export, segmentationType)
            return
        paths = [path] if isinstance(path, str) else path
        if recursive:
            self.segment_all(paths, force, ecotaxa_export, segmentationType)
        else:
            self.segment_list(paths, force, ecotaxa_export, segmentationType)

    ################################################################################
    # While loop for capturing commands from Node-RED
    ################################################################################
    @logger.catch
    def run(self):
        """This is the function that needs to be started to create a thread"""
        logger.info(f"The segmenter control thread has been started in process {os.getpid()}")

        # MQTT Service connection
        self.segmenter_client = planktoscope.mqtt.MQTT_Client(
            topic="segmenter/#", name="segmenter_client"
        )

        # Publish the status "Ready" to via MQTT to Node-RED
        self.segmenter_client.client.publish("status/segmenter", '{"status":"Ready"}')

        logger.success("Segmenter is READY!")

        # This is the loop
        while not self.stop_event.is_set():
            self.treat_message()
            time.sleep(0.5)

        logger.info("Shutting down the segmenter process")
        self.segmenter_client.client.publish("status/segmenter", '{"status":"Dead"}')
        self.segmenter_client.shutdown()
        logger.success("Segmenter process shut down! See you!")


# This is called if this script is launched directly
if __name__ == "__main__":
    # TODO This should be a test suite for this library
    pass
