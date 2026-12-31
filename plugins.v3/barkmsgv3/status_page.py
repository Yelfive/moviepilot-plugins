"""Read-only, native MoviePilot detail cards; no custom JavaScript."""

def text_node(text, css=""):
    return {"component": "div", "props": {"class": css}, "text": str(text)}


def status_page(title, status, color, metrics, details, footnote):
    """Render a compact responsive snapshot without leaking raw payloads."""
    cards = []
    for label, value in metrics:
        cards.append({"component": "VCol", "props": {"cols": 6, "sm": 4},
                      "content": [{"component": "VCard", "props": {"variant": "outlined", "class": "h-100"},
                                   "content": [{"component": "VCardText", "props": {"class": "pa-4"},
                                                "content": [text_node(label, "text-caption text-medium-emphasis"),
                                                            text_node(value, "text-h5 font-weight-bold mt-1")]}]}]})
    rows = []
    for label, value in details:
        rows.append({"component": "div", "props": {"class": "d-flex flex-wrap align-center justify-space-between ga-2 py-2"},
                     "content": [text_node(label, "text-body-2 text-medium-emphasis"),
                                 text_node(value, "text-body-2 font-weight-medium text-break")]})
    return [{"component": "div", "props": {"class": "pa-2"},
             "content": [
                 {"component": "div", "props": {"class": "d-flex flex-wrap align-center justify-space-between mb-3 ga-2"},
                  "content": [text_node(title, "text-h6 font-weight-bold"),
                              {"component": "VChip", "props": {"color": color, "variant": "tonal", "size": "small"}, "text": status}]},
                 {"component": "VRow", "props": {"dense": True}, "content": cards},
                 {"component": "VCard", "props": {"variant": "outlined", "class": "mt-4"},
                  "content": [{"component": "VCardText", "props": {"class": "py-2"}, "content": rows}]},
                 text_node(footnote, "text-caption text-medium-emphasis mt-3"),
             ]}]
