import os
from cloudinary_storage.storage import MediaCloudinaryStorage


class VynzoraMediaCloudinaryStorage(MediaCloudinaryStorage):

    def _get_resource_type(self, name):
        extension = os.path.splitext(name)[1].lower()

        if extension == ".docx":
            return "raw"

        return "image"
