"""The GraphQL operations of the x.com web app: name, query id and feature flags.

The web app calls ``/i/api/graphql/<query id>/<name>`` with ``variables`` (what to fetch), ``features`` and
sometimes ``fieldToggles`` (flags of its current build). X changes the query ids and the flags with each release,
so they are not only built in: ``x-cli config import-curl`` saves the ones of a captured request to
``~/.config/x-cli/operations.json``, which overrides the built-in ones.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path
from typing import Any

from x_cli.config import CONFIG_DIR
from x_cli.errors import ConfigError

OPERATIONS_FILE = CONFIG_DIR / "operations.json"


@dataclass(frozen=True)
class Operation:
    name: str
    query_id: str
    method: str = "GET"
    features: dict[str, Any] = field(default_factory=dict)
    field_toggles: dict[str, Any] = field(default_factory=dict)
    #: variables of the captured request, as an example of what this operation takes
    variables: dict[str, Any] = field(default_factory=dict)

    @property
    def path(self) -> str:
        return f"/i/api/graphql/{self.query_id}/{self.name}"

    def payload(self, variables: dict[str, Any]) -> dict[str, str]:
        """The query string (GET) of a call, JSON-encoded the way the web app does."""
        params = {"variables": _dumps(variables), "features": _dumps(self.features)}
        if self.field_toggles:
            params["fieldToggles"] = _dumps(self.field_toggles)
        return params

    def body(self, variables: dict[str, Any]) -> dict[str, Any]:
        """The JSON body of a call (POST)."""
        body: dict[str, Any] = {"variables": variables, "features": self.features, "queryId": self.query_id}
        if self.field_toggles:
            body["fieldToggles"] = self.field_toggles
        return body


def _dumps(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"))


# Built-in operations, from requests captured in the web app (see the README, "Adding an operation"). An import
# with `x-cli config import-curl` replaces them, for when x.com changes its query ids or feature flags.
BUILTIN: dict[str, Operation] = {
    "SearchTimeline": Operation(
        name="SearchTimeline",
        query_id="vLHjqbDv7TPFMBkIIO1nOA",  # captured 2026-11-23
        features={
            "articles_preview_enabled": True,
            "c9s_tweet_anatomy_moderator_badge_enabled": True,
            "communities_web_enable_tweet_community_results_fetch": True,
            "content_disclosure_ai_generated_indicator_enabled": True,
            "content_disclosure_indicator_enabled": True,
            "creator_subscriptions_tweet_preview_api_enabled": True,
            "freedom_of_speech_not_reach_fetch_enabled": True,
            "graphql_is_translatable_rweb_tweet_is_translatable_enabled": True,
            "longform_notetweets_consumption_enabled": True,
            "longform_notetweets_inline_media_enabled": False,
            "longform_notetweets_rich_text_read_enabled": True,
            "post_ctas_fetch_enabled": True,
            "premium_content_api_read_enabled": False,
            "profile_label_improvements_pcf_label_in_post_enabled": True,
            "responsive_web_edit_tweet_api_enabled": True,
            "responsive_web_enhance_cards_enabled": False,
            "responsive_web_graphql_timeline_navigation_enabled": True,
            "responsive_web_grok_analysis_button_from_backend": True,
            "responsive_web_grok_analyze_button_fetch_trends_enabled": False,
            "responsive_web_grok_analyze_post_followups_enabled": True,
            "responsive_web_grok_annotations_enabled": True,
            "responsive_web_grok_community_note_auto_translation_is_enabled": True,
            "responsive_web_grok_image_annotation_enabled": True,
            "responsive_web_grok_imagine_annotation_enabled": True,
            "responsive_web_grok_share_attachment_enabled": True,
            "responsive_web_grok_show_grok_translated_post": True,
            "responsive_web_jetfuel_frame": True,
            "responsive_web_made_on_x_label_enabled": False,
            "responsive_web_nested_quote_preview_enabled": True,
            "responsive_web_profile_redirect_enabled": True,
            "responsive_web_twitter_article_tweet_consumption_enabled": True,
            "rweb_cashtags_composer_attachment_enabled": True,
            "rweb_cashtags_enabled": True,
            "rweb_conversational_replies_downvote_enabled": False,
            "rweb_sports_post_context_enabled": True,
            "rweb_tipjar_consumption_enabled": False,
            "rweb_video_screen_enabled": False,
            "standardized_nudges_misinfo": True,
            "tweet_with_visibility_results_prefer_gql_limited_actions_policy_enabled": True,
            "verified_phone_label_enabled": False,
            "view_counts_everywhere_api_enabled": True,
            "x_elections_post_context_enabled": True,
        },
        variables={
            "rawQuery": "python",
            "count": 20,
            "querySource": "typed_query",
            "product": "Latest",
            "withGrokTranslatedBio": False,
            "withQuickPromoteEligibilityTweetFields": False,
        },
    ),
    "UserByScreenName": Operation(
        name="UserByScreenName",
        query_id="AMIBMjtxEEATh4z8V9GtRg",  # captured 2026-11-23
        features={
            "hidden_profile_subscriptions_enabled": True,
            "profile_label_improvements_pcf_label_in_post_enabled": True,
            "responsive_web_profile_redirect_enabled": True,
            "rweb_tipjar_consumption_enabled": False,
            "verified_phone_label_enabled": False,
            "subscriptions_verification_info_is_identity_verified_enabled": True,
            "subscriptions_verification_info_verified_since_enabled": True,
            "highlights_tweets_tab_ui_enabled": True,
            "responsive_web_twitter_article_notes_tab_enabled": True,
            "subscriptions_feature_can_gift_premium": False,
            "creator_subscriptions_tweet_preview_api_enabled": True,
            "responsive_web_graphql_timeline_navigation_enabled": True,
        },
        field_toggles={"withPayments": False, "withAuxiliaryUserLabels": True},
        variables={"screen_name": "NASA", "withGrokTranslatedBio": False},
    ),
    "UserOriginalsTimeline": Operation(
        name="UserOriginalsTimeline",
        query_id="ZFKu1DFS63hgrkLzR3Hsdw",  # captured 2026-11-23
        features={
            "rweb_video_screen_enabled": False,
            "rweb_cashtags_enabled": True,
            "profile_label_improvements_pcf_label_in_post_enabled": True,
            "responsive_web_profile_redirect_enabled": True,
            "rweb_tipjar_consumption_enabled": False,
            "verified_phone_label_enabled": False,
            "creator_subscriptions_tweet_preview_api_enabled": True,
            "responsive_web_graphql_timeline_navigation_enabled": True,
            "premium_content_api_read_enabled": False,
            "communities_web_enable_tweet_community_results_fetch": True,
            "c9s_tweet_anatomy_moderator_badge_enabled": True,
            "responsive_web_grok_analyze_button_fetch_trends_enabled": False,
            "responsive_web_grok_analyze_post_followups_enabled": True,
            "rweb_cashtags_composer_attachment_enabled": True,
            "responsive_web_jetfuel_frame": True,
            "rweb_sports_post_context_enabled": True,
            "x_elections_post_context_enabled": True,
            "responsive_web_grok_share_attachment_enabled": True,
            "responsive_web_grok_annotations_enabled": True,
            "articles_preview_enabled": True,
            "responsive_web_edit_tweet_api_enabled": True,
            "rweb_conversational_replies_downvote_enabled": False,
            "graphql_is_translatable_rweb_tweet_is_translatable_enabled": True,
            "view_counts_everywhere_api_enabled": True,
            "longform_notetweets_consumption_enabled": True,
            "responsive_web_twitter_article_tweet_consumption_enabled": True,
            "content_disclosure_indicator_enabled": True,
            "content_disclosure_ai_generated_indicator_enabled": True,
            "responsive_web_grok_show_grok_translated_post": True,
            "responsive_web_grok_analysis_button_from_backend": True,
            "post_ctas_fetch_enabled": True,
            "freedom_of_speech_not_reach_fetch_enabled": True,
            "standardized_nudges_misinfo": True,
            "tweet_with_visibility_results_prefer_gql_limited_actions_policy_enabled": True,
            "longform_notetweets_rich_text_read_enabled": True,
            "longform_notetweets_inline_media_enabled": False,
            "responsive_web_nested_quote_preview_enabled": True,
            "responsive_web_grok_image_annotation_enabled": True,
            "responsive_web_grok_imagine_annotation_enabled": True,
            "responsive_web_made_on_x_label_enabled": False,
            "responsive_web_grok_community_note_auto_translation_is_enabled": True,
            "responsive_web_enhance_cards_enabled": False,
        },
        field_toggles={"withPayments": False, "withArticlePlainText": False},
        variables={
            "userId": "11348282",
            "count": 20,
            "includePromotedContent": False,
            "withQuickPromoteEligibilityTweetFields": False,
            "withVoice": True,
        },
    ),
    "UserRepliesTimeline": Operation(
        name="UserRepliesTimeline",
        query_id="fpl-c0_APDI3nZ1CeeBMbg",  # captured 2026-11-23
        features={
            "rweb_video_screen_enabled": False,
            "rweb_cashtags_enabled": True,
            "profile_label_improvements_pcf_label_in_post_enabled": True,
            "responsive_web_profile_redirect_enabled": True,
            "rweb_tipjar_consumption_enabled": False,
            "verified_phone_label_enabled": False,
            "creator_subscriptions_tweet_preview_api_enabled": True,
            "responsive_web_graphql_timeline_navigation_enabled": True,
            "premium_content_api_read_enabled": False,
            "communities_web_enable_tweet_community_results_fetch": True,
            "c9s_tweet_anatomy_moderator_badge_enabled": True,
            "responsive_web_grok_analyze_button_fetch_trends_enabled": False,
            "responsive_web_grok_analyze_post_followups_enabled": True,
            "rweb_cashtags_composer_attachment_enabled": True,
            "responsive_web_jetfuel_frame": True,
            "rweb_sports_post_context_enabled": True,
            "x_elections_post_context_enabled": True,
            "responsive_web_grok_share_attachment_enabled": True,
            "responsive_web_grok_annotations_enabled": True,
            "articles_preview_enabled": True,
            "responsive_web_edit_tweet_api_enabled": True,
            "rweb_conversational_replies_downvote_enabled": False,
            "graphql_is_translatable_rweb_tweet_is_translatable_enabled": True,
            "view_counts_everywhere_api_enabled": True,
            "longform_notetweets_consumption_enabled": True,
            "responsive_web_twitter_article_tweet_consumption_enabled": True,
            "content_disclosure_indicator_enabled": True,
            "content_disclosure_ai_generated_indicator_enabled": True,
            "responsive_web_grok_show_grok_translated_post": True,
            "responsive_web_grok_analysis_button_from_backend": True,
            "post_ctas_fetch_enabled": True,
            "freedom_of_speech_not_reach_fetch_enabled": True,
            "standardized_nudges_misinfo": True,
            "tweet_with_visibility_results_prefer_gql_limited_actions_policy_enabled": True,
            "longform_notetweets_rich_text_read_enabled": True,
            "longform_notetweets_inline_media_enabled": False,
            "responsive_web_nested_quote_preview_enabled": True,
            "responsive_web_grok_image_annotation_enabled": True,
            "responsive_web_grok_imagine_annotation_enabled": True,
            "responsive_web_made_on_x_label_enabled": False,
            "responsive_web_grok_community_note_auto_translation_is_enabled": True,
            "responsive_web_enhance_cards_enabled": False,
        },
        field_toggles={"withPayments": False, "withArticlePlainText": False},
        variables={
            "userId": "11348282",
            "count": 20,
            "includePromotedContent": False,
            "withCommunity": True,
            "withVoice": True,
        },
    ),
    "UserRepostsTimeline": Operation(
        name="UserRepostsTimeline",
        query_id="bWzOK-jDN4SYVcF6AQ22Qw",  # captured 2026-11-23
        features={
            "rweb_video_screen_enabled": False,
            "rweb_cashtags_enabled": True,
            "profile_label_improvements_pcf_label_in_post_enabled": True,
            "responsive_web_profile_redirect_enabled": True,
            "rweb_tipjar_consumption_enabled": False,
            "verified_phone_label_enabled": False,
            "creator_subscriptions_tweet_preview_api_enabled": True,
            "responsive_web_graphql_timeline_navigation_enabled": True,
            "premium_content_api_read_enabled": False,
            "communities_web_enable_tweet_community_results_fetch": True,
            "c9s_tweet_anatomy_moderator_badge_enabled": True,
            "responsive_web_grok_analyze_button_fetch_trends_enabled": False,
            "responsive_web_grok_analyze_post_followups_enabled": True,
            "rweb_cashtags_composer_attachment_enabled": True,
            "responsive_web_jetfuel_frame": True,
            "rweb_sports_post_context_enabled": True,
            "x_elections_post_context_enabled": True,
            "responsive_web_grok_share_attachment_enabled": True,
            "responsive_web_grok_annotations_enabled": True,
            "articles_preview_enabled": True,
            "responsive_web_edit_tweet_api_enabled": True,
            "rweb_conversational_replies_downvote_enabled": False,
            "graphql_is_translatable_rweb_tweet_is_translatable_enabled": True,
            "view_counts_everywhere_api_enabled": True,
            "longform_notetweets_consumption_enabled": True,
            "responsive_web_twitter_article_tweet_consumption_enabled": True,
            "content_disclosure_indicator_enabled": True,
            "content_disclosure_ai_generated_indicator_enabled": True,
            "responsive_web_grok_show_grok_translated_post": True,
            "responsive_web_grok_analysis_button_from_backend": True,
            "post_ctas_fetch_enabled": True,
            "freedom_of_speech_not_reach_fetch_enabled": True,
            "standardized_nudges_misinfo": True,
            "tweet_with_visibility_results_prefer_gql_limited_actions_policy_enabled": True,
            "longform_notetweets_rich_text_read_enabled": True,
            "longform_notetweets_inline_media_enabled": False,
            "responsive_web_nested_quote_preview_enabled": True,
            "responsive_web_grok_image_annotation_enabled": True,
            "responsive_web_grok_imagine_annotation_enabled": True,
            "responsive_web_made_on_x_label_enabled": False,
            "responsive_web_grok_community_note_auto_translation_is_enabled": True,
            "responsive_web_enhance_cards_enabled": False,
        },
        field_toggles={"withPayments": False, "withArticlePlainText": False},
        variables={"userId": "11348282", "count": 20, "includePromotedContent": False, "withVoice": True},
    ),
    "UserVideoTimeline": Operation(
        name="UserVideoTimeline",
        query_id="1UmMb8X-BFHS98GG6DyRsQ",  # captured 2026-11-23
        features={
            "rweb_video_screen_enabled": False,
            "rweb_cashtags_enabled": True,
            "profile_label_improvements_pcf_label_in_post_enabled": True,
            "responsive_web_profile_redirect_enabled": True,
            "rweb_tipjar_consumption_enabled": False,
            "verified_phone_label_enabled": False,
            "creator_subscriptions_tweet_preview_api_enabled": True,
            "responsive_web_graphql_timeline_navigation_enabled": True,
            "premium_content_api_read_enabled": False,
            "communities_web_enable_tweet_community_results_fetch": True,
            "c9s_tweet_anatomy_moderator_badge_enabled": True,
            "responsive_web_grok_analyze_button_fetch_trends_enabled": False,
            "responsive_web_grok_analyze_post_followups_enabled": True,
            "rweb_cashtags_composer_attachment_enabled": True,
            "responsive_web_jetfuel_frame": True,
            "rweb_sports_post_context_enabled": True,
            "x_elections_post_context_enabled": True,
            "responsive_web_grok_share_attachment_enabled": True,
            "responsive_web_grok_annotations_enabled": True,
            "articles_preview_enabled": True,
            "responsive_web_edit_tweet_api_enabled": True,
            "rweb_conversational_replies_downvote_enabled": False,
            "graphql_is_translatable_rweb_tweet_is_translatable_enabled": True,
            "view_counts_everywhere_api_enabled": True,
            "longform_notetweets_consumption_enabled": True,
            "responsive_web_twitter_article_tweet_consumption_enabled": True,
            "content_disclosure_indicator_enabled": True,
            "content_disclosure_ai_generated_indicator_enabled": True,
            "responsive_web_grok_show_grok_translated_post": True,
            "responsive_web_grok_analysis_button_from_backend": True,
            "post_ctas_fetch_enabled": True,
            "freedom_of_speech_not_reach_fetch_enabled": True,
            "standardized_nudges_misinfo": True,
            "tweet_with_visibility_results_prefer_gql_limited_actions_policy_enabled": True,
            "longform_notetweets_rich_text_read_enabled": True,
            "longform_notetweets_inline_media_enabled": False,
            "responsive_web_nested_quote_preview_enabled": True,
            "responsive_web_grok_image_annotation_enabled": True,
            "responsive_web_grok_imagine_annotation_enabled": True,
            "responsive_web_made_on_x_label_enabled": False,
            "responsive_web_grok_community_note_auto_translation_is_enabled": True,
            "responsive_web_enhance_cards_enabled": False,
        },
        field_toggles={"withPayments": False, "withArticlePlainText": False},
        variables={
            "userId": "11348282",
            "count": 20,
            "includePromotedContent": False,
            "withClientEventToken": False,
            "withBirdwatchNotes": False,
            "withVoice": True,
        },
    ),
    "Followers": Operation(
        name="Followers",
        query_id="Xe3y9_ndZ9-RtWz8zd_wpg",  # captured 2026-11-23
        features={
            "rweb_video_screen_enabled": False,
            "rweb_cashtags_enabled": True,
            "profile_label_improvements_pcf_label_in_post_enabled": True,
            "responsive_web_profile_redirect_enabled": True,
            "rweb_tipjar_consumption_enabled": False,
            "verified_phone_label_enabled": False,
            "creator_subscriptions_tweet_preview_api_enabled": True,
            "responsive_web_graphql_timeline_navigation_enabled": True,
            "premium_content_api_read_enabled": False,
            "communities_web_enable_tweet_community_results_fetch": True,
            "c9s_tweet_anatomy_moderator_badge_enabled": True,
            "responsive_web_grok_analyze_button_fetch_trends_enabled": False,
            "responsive_web_grok_analyze_post_followups_enabled": True,
            "rweb_cashtags_composer_attachment_enabled": True,
            "responsive_web_jetfuel_frame": True,
            "rweb_sports_post_context_enabled": True,
            "x_elections_post_context_enabled": True,
            "responsive_web_grok_share_attachment_enabled": True,
            "responsive_web_grok_annotations_enabled": True,
            "articles_preview_enabled": True,
            "responsive_web_edit_tweet_api_enabled": True,
            "rweb_conversational_replies_downvote_enabled": False,
            "graphql_is_translatable_rweb_tweet_is_translatable_enabled": True,
            "view_counts_everywhere_api_enabled": True,
            "longform_notetweets_consumption_enabled": True,
            "responsive_web_twitter_article_tweet_consumption_enabled": True,
            "content_disclosure_indicator_enabled": True,
            "content_disclosure_ai_generated_indicator_enabled": True,
            "responsive_web_grok_show_grok_translated_post": True,
            "responsive_web_grok_analysis_button_from_backend": True,
            "post_ctas_fetch_enabled": True,
            "freedom_of_speech_not_reach_fetch_enabled": True,
            "standardized_nudges_misinfo": True,
            "tweet_with_visibility_results_prefer_gql_limited_actions_policy_enabled": True,
            "longform_notetweets_rich_text_read_enabled": True,
            "longform_notetweets_inline_media_enabled": False,
            "responsive_web_nested_quote_preview_enabled": True,
            "responsive_web_grok_image_annotation_enabled": True,
            "responsive_web_grok_imagine_annotation_enabled": True,
            "responsive_web_made_on_x_label_enabled": False,
            "responsive_web_grok_community_note_auto_translation_is_enabled": True,
            "responsive_web_enhance_cards_enabled": False,
        },
        variables={"userId": "11348282", "count": 20, "includePromotedContent": False, "withGrokTranslatedBio": False},
    ),
    "Following": Operation(
        name="Following",
        query_id="eDqlbOS46zda8jDT8dEQ_Q",  # captured 2026-11-23
        features={
            "rweb_video_screen_enabled": False,
            "rweb_cashtags_enabled": True,
            "profile_label_improvements_pcf_label_in_post_enabled": True,
            "responsive_web_profile_redirect_enabled": True,
            "rweb_tipjar_consumption_enabled": False,
            "verified_phone_label_enabled": False,
            "creator_subscriptions_tweet_preview_api_enabled": True,
            "responsive_web_graphql_timeline_navigation_enabled": True,
            "premium_content_api_read_enabled": False,
            "communities_web_enable_tweet_community_results_fetch": True,
            "c9s_tweet_anatomy_moderator_badge_enabled": True,
            "responsive_web_grok_analyze_button_fetch_trends_enabled": False,
            "responsive_web_grok_analyze_post_followups_enabled": True,
            "rweb_cashtags_composer_attachment_enabled": True,
            "responsive_web_jetfuel_frame": True,
            "rweb_sports_post_context_enabled": True,
            "x_elections_post_context_enabled": True,
            "responsive_web_grok_share_attachment_enabled": True,
            "responsive_web_grok_annotations_enabled": True,
            "articles_preview_enabled": True,
            "responsive_web_edit_tweet_api_enabled": True,
            "rweb_conversational_replies_downvote_enabled": False,
            "graphql_is_translatable_rweb_tweet_is_translatable_enabled": True,
            "view_counts_everywhere_api_enabled": True,
            "longform_notetweets_consumption_enabled": True,
            "responsive_web_twitter_article_tweet_consumption_enabled": True,
            "content_disclosure_indicator_enabled": True,
            "content_disclosure_ai_generated_indicator_enabled": True,
            "responsive_web_grok_show_grok_translated_post": True,
            "responsive_web_grok_analysis_button_from_backend": True,
            "post_ctas_fetch_enabled": True,
            "freedom_of_speech_not_reach_fetch_enabled": True,
            "standardized_nudges_misinfo": True,
            "tweet_with_visibility_results_prefer_gql_limited_actions_policy_enabled": True,
            "longform_notetweets_rich_text_read_enabled": True,
            "longform_notetweets_inline_media_enabled": False,
            "responsive_web_nested_quote_preview_enabled": True,
            "responsive_web_grok_image_annotation_enabled": True,
            "responsive_web_grok_imagine_annotation_enabled": True,
            "responsive_web_made_on_x_label_enabled": False,
            "responsive_web_grok_community_note_auto_translation_is_enabled": True,
            "responsive_web_enhance_cards_enabled": False,
        },
        variables={"userId": "11348282", "count": 20, "includePromotedContent": False, "withGrokTranslatedBio": False},
    ),
    "BlueVerifiedFollowers": Operation(
        name="BlueVerifiedFollowers",
        query_id="HP_mH6gi0qyrYpnRxVovew",  # captured 2026-11-23
        features={
            "rweb_video_screen_enabled": False,
            "rweb_cashtags_enabled": True,
            "profile_label_improvements_pcf_label_in_post_enabled": True,
            "responsive_web_profile_redirect_enabled": True,
            "rweb_tipjar_consumption_enabled": False,
            "verified_phone_label_enabled": False,
            "creator_subscriptions_tweet_preview_api_enabled": True,
            "responsive_web_graphql_timeline_navigation_enabled": True,
            "premium_content_api_read_enabled": False,
            "communities_web_enable_tweet_community_results_fetch": True,
            "c9s_tweet_anatomy_moderator_badge_enabled": True,
            "responsive_web_grok_analyze_button_fetch_trends_enabled": False,
            "responsive_web_grok_analyze_post_followups_enabled": True,
            "rweb_cashtags_composer_attachment_enabled": True,
            "responsive_web_jetfuel_frame": True,
            "rweb_sports_post_context_enabled": True,
            "x_elections_post_context_enabled": True,
            "responsive_web_grok_share_attachment_enabled": True,
            "responsive_web_grok_annotations_enabled": True,
            "articles_preview_enabled": True,
            "responsive_web_edit_tweet_api_enabled": True,
            "rweb_conversational_replies_downvote_enabled": False,
            "graphql_is_translatable_rweb_tweet_is_translatable_enabled": True,
            "view_counts_everywhere_api_enabled": True,
            "longform_notetweets_consumption_enabled": True,
            "responsive_web_twitter_article_tweet_consumption_enabled": True,
            "content_disclosure_indicator_enabled": True,
            "content_disclosure_ai_generated_indicator_enabled": True,
            "responsive_web_grok_show_grok_translated_post": True,
            "responsive_web_grok_analysis_button_from_backend": True,
            "post_ctas_fetch_enabled": True,
            "freedom_of_speech_not_reach_fetch_enabled": True,
            "standardized_nudges_misinfo": True,
            "tweet_with_visibility_results_prefer_gql_limited_actions_policy_enabled": True,
            "longform_notetweets_rich_text_read_enabled": True,
            "longform_notetweets_inline_media_enabled": False,
            "responsive_web_nested_quote_preview_enabled": True,
            "responsive_web_grok_image_annotation_enabled": True,
            "responsive_web_grok_imagine_annotation_enabled": True,
            "responsive_web_made_on_x_label_enabled": False,
            "responsive_web_grok_community_note_auto_translation_is_enabled": True,
            "responsive_web_enhance_cards_enabled": False,
        },
        variables={"userId": "11348282", "count": 20, "includePromotedContent": False, "withGrokTranslatedBio": False},
    ),
}


def load_saved(path: Path | None = None) -> dict[str, Operation]:
    path = path or OPERATIONS_FILE
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return {name: Operation(**data) for name, data in raw.items()}
    except (ValueError, TypeError) as exc:
        raise ConfigError(f"{path} is not a valid operations file: {exc}") from exc


def save(operation: Operation, path: Path | None = None) -> None:
    """Add or replace an operation in the operations file."""
    path = path or OPERATIONS_FILE
    saved = {name: asdict(op) for name, op in load_saved(path).items()}
    saved[operation.name] = asdict(operation)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(saved, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def all_operations(path: Path | None = None) -> dict[str, Operation]:
    return {**BUILTIN, **load_saved(path)}


def get(name: str, path: Path | None = None) -> Operation:
    operations = all_operations(path)
    if name not in operations:
        known = ", ".join(sorted(operations)) or "none yet"
        raise ConfigError(
            f"Unknown GraphQL operation {name!r} (known: {known}). Copy a request of the web app that uses it "
            "as cURL and run `x-cli config import-curl FILE`.",
        )
    return operations[name]
