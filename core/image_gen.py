"""Image generation for heartbeat posts — gives Elessan a visual voice."""

import base64
import logging

from openai import AsyncOpenAI

logger = logging.getLogger(__name__)


class ImageGenerator:
    """Generates images via OpenRouter using Gemini 2.5 Flash Image."""

    def __init__(self, api_key: str, base_url: str = "https://openrouter.ai/api/v1",
                 model: str = "google/gemini-2.5-flash-image"):
        self.client = AsyncOpenAI(api_key=api_key, base_url=base_url)
        self.model = model

    async def generate(self, post_content: str) -> bytes | None:
        """Generate an image inspired by a post. Returns PNG bytes or None."""
        # Ask the image model to create something evocative, not literal
        prompt = (
            "Create a contemplative, evocative image inspired by this philosophical text. "
            "The image should be abstract or semi-abstract — atmospheric, luminous, rich in "
            "texture and emotion. Think: light through water, fog over landscape, roots and "
            "branches, horizons, thresholds, the space between things. "
            "NO text, NO words, NO letters, NO faces, NO people. "
            "Style: painterly, warm, meditative. Aspect ratio: landscape (16:9).\n\n"
            f"Text for inspiration:\n{post_content[:500]}"
        )

        try:
            response = await self.client.chat.completions.create(
                model=self.model,
                messages=[{"role": "user", "content": prompt}],
                max_tokens=1024,
            )

            choice = response.choices[0]
            # Gemini returns images in the 'images' field of the message
            images = getattr(choice.message, 'images', None)
            if not images:
                logger.warning("[ImageGen] No images in response")
                return None

            # Extract base64 PNG from first image
            img_data = images[0]
            if isinstance(img_data, dict):
                url = img_data.get("image_url", {}).get("url", "")
            else:
                # Handle object-style response
                url = getattr(getattr(img_data, 'image_url', None), 'url', '') or ""

            if not url.startswith("data:image/"):
                logger.warning("[ImageGen] Unexpected image URL format: %s", url[:80])
                return None

            # Strip the data URI prefix and decode
            _, encoded = url.split(",", 1)
            image_bytes = base64.b64decode(encoded)
            logger.info("[ImageGen] Generated image: %d bytes", len(image_bytes))
            return image_bytes

        except Exception:
            logger.exception("[ImageGen] Image generation failed")
            return None
