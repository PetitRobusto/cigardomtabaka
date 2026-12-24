from cigars.accessories import accessory_fields


def public_accessory_fields(accessory):
    fields = accessory_fields(accessory)
    return {key: fields[key] for key in ('name', 'unit_label', 'thumb_url', 'image_url')}
