"""カタログ API のビュー。すべて request.user でスコープされる。"""
from django.db import transaction
from django.db.models import Count
from django.db.models.functions import TruncMonth, TruncYear
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from .models import (
    CartItem,
    RentalHistory,
    RentalShop,
    Series,
    ShopAvailability,
    VolumeCover,
)
from .serializers import (
    AvailabilityUpdateSerializer,
    CartItemSerializer,
    RentalHistorySerializer,
    RentalShopSerializer,
    SeriesSerializer,
    VolumeCoverSerializer,
)
from .services import rakuten


class SeriesViewSet(viewsets.ModelViewSet):
    """シリーズの CRUD ＋ 検索・表紙・貸出状況。"""

    serializer_class = SeriesSerializer
    # 一覧は全件返す。DRF の PAGE_SIZE=100 で切られると、フロントは 1 ページ目しか
    # 見ないので、お気に入り度の低いシリーズから順に画面に出なくなる（2026-11-15 の
    # Readee 取り込みで進行中が 100 件を超えて発覚）。
    pagination_class = None

    def get_queryset(self):
        qs = (
            Series.objects.filter(user=self.request.user)
            .prefetch_related("covers", "availabilities", "cart_items")
        )
        status_param = self.request.query_params.get("status")
        if status_param:
            qs = qs.filter(status=status_param)
        return qs

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        ctx["shop_id"] = self.request.query_params.get("shop")
        return ctx

    def perform_update(self, serializer):
        """更新後に完結判定を再評価する（total_volumes を後から設定した場合に対応）。"""
        series = serializer.save()
        series.recalculate_current_volume()

    @action(detail=False, methods=["get"])
    def search(self, request):
        """楽天ブックス・楽天Koboでシリーズ候補を検索する。"""
        query = request.query_params.get("q", "")
        candidates = rakuten.search_series(query)
        # 登録済みの作品には既存シリーズを添える（追加画面で重複登録を止めるため）
        owned = {}
        for s in Series.objects.filter(user=request.user).only("id", "title", "status"):
            owned.setdefault(rakuten.series_key(s.title), s)
        for cand in candidates:
            hit = owned.get(rakuten.series_key(cand["title"]))
            cand["existing_series"] = (
                {"id": hit.id, "title": hit.title, "status": hit.status} if hit else None
            )
        return Response(candidates)

    @action(detail=True, methods=["get", "put"], url_path="cover")
    def cover(self, request, pk=None):
        """巻の表紙を取得（GET・未取得なら楽天遅延取得）／設定（PUT）。"""
        series = self.get_object()
        if request.method == "GET":
            volume = int(request.query_params.get("volume", series.next_volume))
            cover = series.covers.filter(volume_number=volume).first()
            if cover is not None:
                return Response(VolumeCoverSerializer(cover).data)
            url, provisional = rakuten.find_volume_cover_cached(series.title, volume)
            if url is None:
                return Response({"volume_number": volume, "resolved_url": None})
            if provisional:
                # 発売前の仮表紙: 表示用にURLは返すが DB には保存しない
                # （キャッシュ期限切れ後の再 fetch で本表紙への差し替えを拾う）
                return Response(
                    {
                        "volume_number": volume,
                        "resolved_url": url,
                        "image_url": url,
                        "source": VolumeCover.SOURCE_RAKUTEN,
                        "provisional": True,
                    }
                )
            cover = VolumeCover.objects.create(
                series=series,
                volume_number=volume,
                image_url=url,
                source=VolumeCover.SOURCE_RAKUTEN,
            )
            return Response(VolumeCoverSerializer(cover).data)

        # PUT: 手動URL設定。画像アップロードは廃止済み。配布済みの旧 iOS アプリは
        # まだファイルを送ってくるので、無視せずエラーにする（無視すると image_url が
        # 空のまま保存され、既存の表紙が消える）。
        if "image_file" in request.data:
            return Response(
                {"detail": "画像のアップロードは廃止しました。画像URLで設定してください。"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        volume = int(request.data.get("volume_number") or series.next_volume)
        cover, _ = VolumeCover.objects.update_or_create(
            series=series,
            volume_number=volume,
            defaults={
                "image_url": request.data.get("image_url", ""),
                "image_file": None,
                "source": VolumeCover.SOURCE_MANUAL,
            },
        )
        return Response(VolumeCoverSerializer(cover).data)

    @action(detail=True, methods=["post"], url_path="bulk_add_history")
    def bulk_add_history(self, request, pk=None):
        """1〜N 巻の読破記録を一括投入する（既読シリーズの登録向け）。

        - 既存巻は unique_together 違反として ignore_conflicts でスキップ。
        - 投入後 recalculate_current_volume で current_volume と完結遷移を更新。
          全巻読破になった場合は wishlist でも completed に移す。
        """
        series = self.get_object()  # 他ユーザー series は queryset でフィルタ→ 404
        try:
            to_volume = int(request.data.get("to_volume"))
        except (TypeError, ValueError):
            return Response(
                {"detail": "to_volume は 1 以上の整数を指定してください。"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if to_volume < 1:
            return Response(
                {"detail": "to_volume は 1 以上を指定してください。"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if to_volume > 10000:
            return Response(
                {"detail": "to_volume は 10000 以下を指定してください。"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        # ignore_conflicts は DB によって返却件数の意味が違うので、
        # 作成前後の差分で正確な件数を出す。
        # transaction.atomic で before/after カウントと bulk_create を囲み、
        # 並行リクエストによる created 不正計上を防ぐ（checkout と同パターン）。
        with transaction.atomic():
            before = series.histories.count()
            now = timezone.now()
            RentalHistory.objects.bulk_create(
                [
                    RentalHistory(
                        user=request.user,
                        series=series,
                        volume_number=v,
                        rented_at=now,
                    )
                    for v in range(1, to_volume + 1)
                ],
                ignore_conflicts=True,
            )
            created = series.histories.count() - before
        series.recalculate_current_volume(promote_wishlist=True)
        return Response(
            {
                "detail": f"{created}件の読破記録を追加しました。",
                "created": created,
                "current_volume": series.current_volume,
                "status": series.status,
            }
        )

    @action(detail=True, methods=["put"], url_path="availability")
    def availability(self, request, pk=None):
        """ショップ別の貸出状況を更新する。status=unknown はレコード削除。"""
        # get_object() だと一覧用の prefetch（表紙・貸出状況・カート）が走り
        # 3 クエリ無駄になるため、所有者チェックだけで取得する。
        series = get_object_or_404(Series, pk=pk, user=request.user)
        serializer = AvailabilityUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        shop = get_object_or_404(
            RentalShop, pk=serializer.validated_data["shop_id"], user=request.user
        )
        new_status = serializer.validated_data["status"]

        if new_status == ShopAvailability.STATUS_UNKNOWN:
            ShopAvailability.objects.filter(series=series, shop=shop).delete()
            return Response({"shop_id": shop.id, "status": ShopAvailability.STATUS_UNKNOWN})

        obj, _ = ShopAvailability.objects.update_or_create(
            series=series,
            shop=shop,
            defaults={"user": request.user, "status": new_status},
        )
        return Response(
            {"shop_id": shop.id, "status": obj.status, "checked_at": obj.checked_at}
        )


class CartItemViewSet(viewsets.ModelViewSet):
    """カート。追加時に次の巻を自動算出し、確定アクションを持つ。"""

    serializer_class = CartItemSerializer
    http_method_names = ["get", "post", "delete"]
    # カートは確定前の小さなリストで全件 1 画面に出す。DRF の PAGE_SIZE=100 で
    # 切られないよう、この ViewSet ではページネーションを無効化する。
    pagination_class = None

    def get_queryset(self):
        return CartItem.objects.filter(user=self.request.user).select_related("series")

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        series = serializer.validated_data["series"]
        if series.user_id != request.user.id:
            return Response(
                {"detail": "他ユーザーのシリーズは追加できません。"},
                status=status.HTTP_403_FORBIDDEN,
            )
        # next_volume = current_volume + 現在のカート内同シリーズ数 + 1
        item = CartItem.objects.create(
            user=request.user, series=series, volume_number=series.next_volume
        )
        return Response(
            CartItemSerializer(item).data, status=status.HTTP_201_CREATED
        )

    @action(detail=False, methods=["post"])
    def checkout(self, request):
        """確定: カート → 読破記録、current_volume 再計算、カート全削除。"""
        items = list(
            CartItem.objects.filter(user=request.user).select_related("series")
        )
        if not items:
            return Response(
                {"detail": "カートが空です。"}, status=status.HTTP_400_BAD_REQUEST
            )
        with transaction.atomic():
            now = timezone.now()
            # bulk_create で N+1 を回避。unique_together に違反する重複は無視する
            # （DB と VPS のレイテンシ次第では、get_or_create を回すと 100件で
            #  gunicorn の worker timeout を超えるため）
            RentalHistory.objects.bulk_create(
                [
                    RentalHistory(
                        user=request.user,
                        series=item.series,
                        volume_number=item.volume_number,
                        rented_at=now,
                    )
                    for item in items
                ],
                ignore_conflicts=True,
            )
            affected = {item.series_id: item.series for item in items}
            CartItem.objects.filter(user=request.user).delete()
            newly_completed = []
            for series in affected.values():
                if series.status == Series.STATUS_DROPPED:
                    # 中断していたシリーズを借りた = 再開したとみなす
                    series.status = Series.STATUS_ACTIVE
                was_completed = series.status == Series.STATUS_COMPLETED
                series.recalculate_current_volume()
                if series.status == Series.STATUS_COMPLETED and not was_completed:
                    newly_completed.append({"id": series.id, "title": series.title})
        return Response(
            {
                "detail": "確定しました。",
                "count": len(items),
                "completed_series": newly_completed,
            }
        )

    @action(detail=False, methods=["post"])
    def clear(self, request):
        """カートを全削除する（確定はしない・巻数は繰り上げない）。"""
        count, _ = CartItem.objects.filter(user=request.user).delete()
        return Response({"detail": "カートを空にしました。", "count": count})


class RentalHistoryViewSet(viewsets.ModelViewSet):
    """読破記録。手動追加と削除で current_volume を再計算する。"""

    serializer_class = RentalHistorySerializer
    http_method_names = ["get", "post", "delete"]

    def get_queryset(self):
        qs = RentalHistory.objects.filter(user=self.request.user).select_related("series")
        series_id = self.request.query_params.get("series_id")
        if series_id:
            qs = qs.filter(series_id=series_id)
        return qs

    def perform_create(self, serializer):
        history = serializer.save(user=self.request.user)
        history.series.recalculate_current_volume()

    def perform_destroy(self, instance):
        series = instance.series
        instance.delete()
        series.recalculate_current_volume()

    @action(detail=False, methods=["get"])
    def stats(self, request):
        """期間（月・年）ごとに読破した巻数を集計して返す（読書統計画面用）。"""
        qs = RentalHistory.objects.filter(user=request.user)

        def by_period(trunc, fmt):
            rows = (
                qs.annotate(period=trunc("rented_at"))
                .values("period")
                .annotate(count=Count("id"))
                .order_by("period")
            )
            return [
                {"period": r["period"].strftime(fmt), "count": r["count"]}
                for r in rows
                if r["period"] is not None
            ]

        return Response(
            {
                "total": qs.count(),
                "monthly": by_period(TruncMonth, "%Y-%m"),
                "yearly": by_period(TruncYear, "%Y"),
            }
        )


class RentalShopViewSet(viewsets.ModelViewSet):
    """レンタルショップのマスタ管理。"""

    serializer_class = RentalShopSerializer
    pagination_class = None  # 全件返す（SeriesViewSet と同じ理由）

    def get_queryset(self):
        return RentalShop.objects.filter(user=self.request.user)
