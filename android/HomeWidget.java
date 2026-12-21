package cn.linze.pilot;

import android.app.PendingIntent;
import android.appwidget.AppWidgetManager;
import android.appwidget.AppWidgetProvider;
import android.content.Context;
import android.content.Intent;
import android.widget.RemoteViews;

/** Navigation only. The launcher never receives private data or a model invocation. */
public class HomeWidget extends AppWidgetProvider {
    @Override public void onUpdate(Context context, AppWidgetManager manager, int[] ids) {
        String pkg = context.getPackageName();
        RemoteViews views = new RemoteViews(pkg,
                context.getResources().getIdentifier("home_widget", "layout", pkg));
        int code = 100;
        for (String name : new String[]{"chat", "tools", "profile"}) {
            Intent open = new Intent(context, Main.class).setAction(pkg + ".widget." + name)
                    .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP | Intent.FLAG_ACTIVITY_SINGLE_TOP);
            views.setOnClickPendingIntent(context.getResources().getIdentifier(name, "id", pkg),
                    PendingIntent.getActivity(context, code++, open, PendingIntent.FLAG_IMMUTABLE));
        }
        manager.updateAppWidget(ids, views);
    }
}
