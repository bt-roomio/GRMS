from functools import cache

from django.contrib.staticfiles import finders
from django.http import HttpResponse, JsonResponse
from django.templatetags.static import static
from django.urls import reverse

from rest_framework.permissions import AllowAny
from rest_framework.views import APIView

from shuttle.asyncapi.generator import build_asyncapi, build_document

# Keep in step with the asyncapi-ui stage of the Dockerfile, which puts the bundle into static.
UI_VERSION = "3.2.3"
UI_STATIC = f"asyncapi/react-component-{UI_VERSION}/"
UI_CDN = f"https://cdn.jsdelivr.net/npm/@asyncapi/react-component@{UI_VERSION}/"
UI = """<!DOCTYPE html>
<html>
<head>
  <title>GRMS WebSocket API</title>
  <meta charset="utf-8">
  <link rel="stylesheet" href="{css}">
</head>
<body>
  <div id="asyncapi"></div>
  <script src="{js}"></script>
  <script>
    AsyncApiStandalone.render(
      {{schema: {{url: "{url}"}}, config: {{show: {{sidebar: true}}, sidebar: {{showOperations: "bySpecTags"}}}}}},
      document.getElementById("asyncapi"),
    );
    // The component renders the stream tags under the title as plain labels:
    // a click scrolls to the first operation carrying that tag.
    document.addEventListener("click", (event) => {{
      const chip = event.target.closest("li > div[title]");
      if (!chip || chip.closest("[id^='operation-']")) return;
      const name = chip.textContent.trim();
      const operation = [...document.querySelectorAll("[id^='operation-']")].find((op) =>
        [...op.querySelectorAll("li > div[title]")].some((tag) => tag.textContent.trim() === name),
      );
      if (operation) {{
        history.replaceState(null, "", "#" + operation.id);
        operation.scrollIntoView();
      }}
    }});
  </script>
  <style>#introduction li > div[title] {{ cursor: pointer; }}</style>
</body>
</html>
"""


@cache
def ui_assets() -> tuple[str, str]:
    """The bundle from static when the image has it, from the CDN otherwise (a local checkout)."""
    if finders.find(UI_STATIC + "index.js"):
        return static(UI_STATIC + "index.js"), static(UI_STATIC + "default.min.css")
    return UI_CDN + "browser/standalone/index.js", UI_CDN + "styles/default.min.css"


# The consumers are fixed for the process lifetime: build the document once.
_document = cache(build_document)


class AsyncApiSchemaView(APIView):
    """AsyncAPI 3.0 document of the WebSocket API (``/api/ws/v2/``)."""

    permission_classes = (AllowAny,)
    schema = None  # not part of the OpenAPI document

    def get(self, request):
        document = build_asyncapi(request.get_host(), request.is_secure(), document=_document())
        return JsonResponse(document, json_dumps_params={"ensure_ascii": False})


class AsyncApiUiView(APIView):
    permission_classes = (AllowAny,)
    schema = None

    def get(self, request):
        js, css = ui_assets()
        return HttpResponse(UI.format(js=js, css=css, url=reverse("asyncapi-schema")))
